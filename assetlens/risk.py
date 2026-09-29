"""Physical risk scoring on top of the asset register.

The bundled hazard model is ILLUSTRATIVE: bands come from simple distance and
state rules and the damage ratios are placeholder numbers. The structure is the
point; swap in FEMA National Risk Index scores and published vulnerability
curves for anything beyond a demo.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .geo import haversine_km
from .schema import AssetRecord

HAZARDS = ["hurricane", "flood", "wildfire"]


@lru_cache(maxsize=1)
def model() -> dict:
    return json.loads((Path(__file__).parent / "data" / "hazard_model.json").read_text())


def _nearest_km(point, coast) -> float:
    return min(haversine_km(point, tuple(c)) for c in coast)


def _band(distance: float, bands: dict) -> str:
    if distance <= bands["high"]:
        return "high"
    if distance <= bands["medium"]:
        return "medium"
    return "low"


def hazard_bands(record: AssetRecord) -> dict[str, str]:
    if record.lat is None or record.lon is None:
        return {h: "unknown" for h in HAZARDS}
    m = model()
    pt = (record.lat, record.lon)
    hurricane = _band(_nearest_km(pt, m["hurricane_coast"]), m["hurricane_bands_km"])
    flood = _band(_nearest_km(pt, m["hurricane_coast"] + m["pacific_coast"]), m["flood_bands_km"])
    if f"{record.city}, {record.state}" in m["floodplain_cities"]:
        flood = "high"
    wildfire = m["wildfire_state_bands"].get(record.state or "", "low")
    return {"hurricane": hurricane, "flood": flood, "wildfire": wildfire}


def score_asset(record: AssetRecord) -> dict:
    bands = hazard_bands(record)
    share = record.fund_share_usd or 0.0
    ratios = model()["damage_ratios"]
    losses = {h: share * ratios[h].get(b, 0.0) for h, b in bands.items()}
    return {"bands": bands, "stress_loss_usd": losses, "fund_share_usd": share}


def portfolio_exposure(records: list[AssetRecord]) -> dict:
    accepted = [r for r in records if r.status == "accepted"]
    out = {
        "asset_count": len(accepted),
        "fund_share_usd": 0.0,
        "by_hazard": {h: {"high": 0.0, "medium": 0.0, "low": 0.0, "unknown": 0.0, "stress_loss_usd": 0.0}
                      for h in HAZARDS},
        "by_fund": {},
    }
    for r in accepted:
        s = score_asset(r)
        out["fund_share_usd"] += s["fund_share_usd"]
        fund = out["by_fund"].setdefault(r.fund_name or r.doc_id, {"fund_share_usd": 0.0, "stress_loss_usd": 0.0})
        fund["fund_share_usd"] += s["fund_share_usd"]
        for h in HAZARDS:
            out["by_hazard"][h][s["bands"][h]] += s["fund_share_usd"]
            out["by_hazard"][h]["stress_loss_usd"] += s["stress_loss_usd"][h]
            fund["stress_loss_usd"] += s["stress_loss_usd"][h]
    return out


def _densify(track: list, step_km: float = 10.0) -> list[tuple[float, float]]:
    pts = [tuple(track[0])]
    for a, b in zip(track, track[1:]):
        n = max(1, int(haversine_km(tuple(a), tuple(b)) // step_km))
        for i in range(1, n + 1):
            t = i / n
            pts.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return pts


def list_scenarios() -> list[dict]:
    return model()["scenarios"]


def run_scenario(scenario_id: str, records: list[AssetRecord]) -> dict:
    sc = next((s for s in model()["scenarios"] if s["id"] == scenario_id), None)
    if sc is None:
        raise KeyError(scenario_id)
    track = _densify(sc["track"])
    hits = []
    for r in records:
        if r.status != "accepted" or r.lat is None:
            continue
        d = min(haversine_km((r.lat, r.lon), p) for p in track)
        zone = next((z for z in sc["zones"] if d <= z["radius_km"]), None)
        if zone is None:
            continue
        share = r.fund_share_usd or 0.0
        hits.append({
            "asset_id": r.asset_id, "asset_name": r.asset_name, "fund_name": r.fund_name,
            "city": r.city, "state": r.state, "distance_km": round(d, 1), "zone": zone["name"],
            "fund_share_usd": share, "loss_usd": share * zone["damage_ratio"],
        })
    hits.sort(key=lambda h: h["loss_usd"], reverse=True)
    return {
        "scenario": sc,
        "assets_in_path": len(hits),
        "value_in_path_usd": sum(h["fund_share_usd"] for h in hits),
        "estimated_loss_usd": sum(h["loss_usd"] for h in hits),
        "hits": hits,
    }
