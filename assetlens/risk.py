"""Physical risk exposure on top of the asset register.

For each accepted asset:

* hazard bands (high, medium, low) for hurricane, flood and wildfire from the
  selected hazard provider (FEMA NRI county ratings by default)
* expected annual loss = fund share value x FEMA's building annual loss rate
  for the county's rating class (NRI model only)
* stress loss = fund share value x an illustrative damage ratio for the band,
  a "what if the hazard hits" number, not a forecast
* for metro or state level assets, the band range across the uncertainty
  circle, so a vague location is reported as a range rather than a point

Exposure rolls these up by hazard band, fund, region, state and asset type.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Optional

from .config import settings
from .hazards import BAND_ORDER, HAZARDS, worst
from .hazards import hurdat, illustrative, nri
from .schema import AssetRecord

STRESS_RATIOS = {  # illustrative placeholders, labelled as such everywhere they are shown
    "hurricane": {"low": 0.0, "medium": 0.04, "high": 0.12, "unknown": 0.0},
    "flood": {"low": 0.0, "medium": 0.03, "high": 0.10, "unknown": 0.0},
    "wildfire": {"low": 0.0, "medium": 0.03, "high": 0.15, "unknown": 0.0},
}
REGIONS = {
    "Northeast": {"CT", "ME", "MA", "NH", "RI", "VT", "NJ", "NY", "PA"},
    "Midwest": {"IL", "IN", "MI", "OH", "WI", "IA", "KS", "MN", "MO", "NE", "ND", "SD"},
    "South": {"DE", "DC", "FL", "GA", "MD", "NC", "SC", "VA", "WV", "AL", "KY", "MS", "TN", "AR", "LA", "OK", "TX"},
    "West": {"AZ", "CO", "ID", "MT", "NV", "NM", "UT", "WY", "AK", "CA", "HI", "OR", "WA"},
}
RANGE_MIN_RADIUS_KM = 15.0
MODEL_NOTES = {
    "nri": ("Hazard bands rank each asset's county by FEMA National Risk Index v1.20 (Dec 2025) expected annual "
            "building loss rate (top 20% of US counties = high, 50-80th percentile = medium). Expected annual loss "
            "= fund share x that rate. Hurricane passes are NOAA HURDAT2 tracks 1950-2015. County averages blur "
            "flood risk, which varies by street. Stress losses use illustrative damage ratios and are not forecasts."),
    "illustrative": ("ILLUSTRATIVE v0 hazard model: bands from distance and state rules, placeholder damage ratios. "
                     "For demonstration only."),
}


def region_of(state: Optional[str]) -> str:
    for name, members in REGIONS.items():
        if state in members:
            return name
    return "Unknown"


def model_note(model: Optional[str] = None) -> str:
    return MODEL_NOTES.get(model or settings().hazard_model, MODEL_NOTES["nri"])


def model() -> dict:  # backwards compatible accessor used by older callers
    return {"_note": model_note(), "scenarios": illustrative.model()["scenarios"]}


def _ring(lat: float, lon: float, radius_km: float, n: int = 8) -> list[tuple[float, float]]:
    pts = [(lat, lon)]
    for k in range(n):
        a = 2 * math.pi * k / n
        dlat = radius_km * math.cos(a) / 110.57
        dlon = radius_km * math.sin(a) / (111.32 * max(0.2, math.cos(math.radians(lat))))
        pts.append((lat + dlat, lon + dlon))
        pts.append((lat + dlat / 2, lon + dlon / 2))
    return pts


@lru_cache(maxsize=4096)
def _bands_at(lat: float, lon: float, model_name: str, city: Optional[str], state: Optional[str],
              fips: Optional[str] = None) -> tuple:
    if model_name == "illustrative":
        b = illustrative.bands_at(lat, lon, city, state)
        return tuple(b[h] for h in HAZARDS), (0.0, 0.0, 0.0), None
    from .geo import county_for

    if fips is None:
        fips, _, _ = county_for(lat, lon)
    c = nri.county_bands(fips)
    if c is None:
        return ("unknown",) * 3, (0.0, 0.0, 0.0), None
    return (tuple(c["bands"][h] for h in HAZARDS), tuple(c["annual_loss_rate"][h] for h in HAZARDS),
            (c["ratings"], fips, c["percentile"]))


@lru_cache(maxsize=4096)
def _passes(lat: float, lon: float) -> tuple[int, int]:
    return hurdat.passes_near(lat, lon, 100.0), hurdat.passes_near(lat, lon, 100.0, hurdat.KT_MAJOR)


def score_asset(record: AssetRecord, model_name: Optional[str] = None, online: Optional[bool] = None) -> dict:
    s = settings()
    model_name = model_name or s.hazard_model
    share = record.fund_share_usd or 0.0
    empty = {h: "unknown" for h in HAZARDS}
    if record.lat is None or record.lon is None:
        return {"bands": empty, "band_range": None, "stress_loss_usd": {h: 0.0 for h in HAZARDS},
                "annual_loss_usd": {h: 0.0 for h in HAZARDS}, "fund_share_usd": share, "details": {},
                "model": model_name}
    lat, lon = round(record.lat, 4), round(record.lon, 4)
    band_t, rate_t, info = _bands_at(lat, lon, model_name, record.city, record.state, record.county_fips)
    bands = dict(zip(HAZARDS, band_t))
    rates = dict(zip(HAZARDS, rate_t))
    details: dict = {}
    if info:
        details["nri_ratings"], details["county_fips"], details["loss_rate_percentile"] = info
        details["annual_loss_rate"] = dict(rates)
    passes, major = _passes(lat, lon)
    details["hurricane_passes_100km_1950_2015"] = passes
    details["major_hurricane_passes_100km_1950_2015"] = major

    online = s.online_hazards if online is None else online
    if online and record.location_precision == "street" and (record.geocode_method or "").endswith("_street"):
        from .hazards.nfhl import flood_zone

        z = flood_zone(record.lat, record.lon)
        if z:
            details["fema_flood_zone"] = z
            if z.get("band"):
                bands["flood"] = z["band"]

    band_range = None
    if (record.location_radius_km or 0) >= RANGE_MIN_RADIUS_KM:
        seen: dict[str, set] = {h: set() for h in HAZARDS}
        for plat, plon in _ring(record.lat, record.lon, record.location_radius_km):
            bt, _, _ = _bands_at(round(plat, 3), round(plon, 3), model_name, record.city, record.state)
            for h, b in zip(HAZARDS, bt):
                if b != "unknown":
                    seen[h].add(b)
        band_range = {h: [min(v, key=BAND_ORDER.get), max(v, key=BAND_ORDER.get)] if v else ["unknown", "unknown"]
                      for h, v in seen.items()}

    stress = {h: share * STRESS_RATIOS[h][bands[h]] for h in HAZARDS}
    annual = {h: share * rates[h] for h in HAZARDS}
    return {"bands": bands, "band_range": band_range, "stress_loss_usd": stress, "annual_loss_usd": annual,
            "fund_share_usd": share, "details": details, "model": model_name}


def current_ids(records: list[AssetRecord]) -> set[str]:
    """Asset ids from each fund's latest report. Earlier quarters stay in the store as history
    (for quarter on quarter checks) but must not be counted again in exposure."""
    latest: dict[str, str] = {}
    for r in records:
        key = r.fund_name or r.doc_id
        if (r.report_date or "") > latest.get(key, ""):
            latest[key] = r.report_date or ""
        latest.setdefault(key, r.report_date or "")
    return {r.asset_id for r in records if (r.report_date or "") == latest[r.fund_name or r.doc_id]}


def current_only(records: list[AssetRecord]) -> list[AssetRecord]:
    ids = current_ids(records)
    return [r for r in records if r.asset_id in ids]


def _bucket() -> dict:
    return {"fund_share_usd": 0.0, "stress_loss_usd": 0.0, "annual_loss_usd": 0.0, "high_any_usd": 0.0, "assets": 0}


def portfolio_exposure(records: list[AssetRecord], model_name: Optional[str] = None) -> dict:
    model_name = model_name or settings().hazard_model
    accepted = [r for r in current_only(records) if r.status == "accepted"]
    out = {
        "model": model_name,
        "asset_count": len(accepted),
        "fund_share_usd": 0.0,
        "stress_loss_usd": 0.0,
        "annual_loss_usd": 0.0,
        "uncertain_location_usd": 0.0,
        "by_hazard": {h: {"high": 0.0, "medium": 0.0, "low": 0.0, "unknown": 0.0, "stress_loss_usd": 0.0,
                          "annual_loss_usd": 0.0, "range_could_be_high_usd": 0.0} for h in HAZARDS},
        "by_fund": {}, "by_region": {}, "by_state": {}, "by_type": {},
        "top_assets": [],
    }
    scored = []
    for r in accepted:
        s = score_asset(r, model_name)
        share = s["fund_share_usd"]
        stress = sum(s["stress_loss_usd"].values())
        annual = sum(s["annual_loss_usd"].values())
        high_any = share if worst(*s["bands"].values()) == "high" else 0.0
        out["fund_share_usd"] += share
        out["stress_loss_usd"] += stress
        out["annual_loss_usd"] += annual
        if s["band_range"]:
            out["uncertain_location_usd"] += share
        for h in HAZARDS:
            hz = out["by_hazard"][h]
            hz[s["bands"][h]] += share
            hz["stress_loss_usd"] += s["stress_loss_usd"][h]
            hz["annual_loss_usd"] += s["annual_loss_usd"][h]
            if s["band_range"] and s["band_range"][h][1] == "high" and s["bands"][h] != "high":
                hz["range_could_be_high_usd"] += share
        for group, key in (("by_fund", r.fund_name or r.doc_id), ("by_region", region_of(r.state)),
                           ("by_state", r.state or "Unknown"), ("by_type", r.asset_type)):
            b = out[group].setdefault(key, _bucket())
            b["fund_share_usd"] += share
            b["stress_loss_usd"] += stress
            b["annual_loss_usd"] += annual
            b["high_any_usd"] += high_any
            b["assets"] += 1
        scored.append((stress, r, s))
    scored.sort(key=lambda t: t[0], reverse=True)
    out["top_assets"] = [{"asset_id": r.asset_id, "asset_name": r.asset_name, "fund_name": r.fund_name,
                          "city": r.city, "state": r.state, "fund_share_usd": s["fund_share_usd"],
                          "stress_loss_usd": stress, "bands": s["bands"]} for stress, r, s in scored[:10]]
    return out


# Scenario entry points live in events.py; re-exported here for older imports
def list_scenarios() -> list[dict]:
    from .events import list_scenarios as _list

    return _list()


def run_scenario(scenario_id: str, records: list[AssetRecord]) -> dict:
    from .events import run_scenario as _run

    return _run(scenario_id, records)
