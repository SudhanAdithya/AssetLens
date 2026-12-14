"""FEMA National Risk Index (v1.20, December 2025), county level.

Two numbers per county and hazard are bundled:

* FEMA's Risk Index rating (Very High ... Very Low), shown for reference. It
  measures total community risk, so it grows with how much is built in the
  county: big metros rate high for almost everything.
* FEMA's expected annual building loss rate (expected annual loss to
  buildings / building exposure), stored as a log code. This is per dollar of
  value, so it is the right measure of how hazardous a location is for an
  asset regardless of the county's size.

Bands come from the loss rate's national percentile across all US counties:
top 20 percent -> high, 50th to 80th -> medium, below -> low. Flood is inland
plus coastal flooding. Expected annual loss for an asset is its fund share
value times the county loss rate. County averages blur flood in particular,
which varies street by street; the optional NFHL overlay (hazards/nfhl.py)
replaces the flood band with the FEMA flood zone at street level points.
"""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from typing import Optional

from ..config import DATA

FIELDS = ["hurricane", "inland_flood", "coastal_flood", "wildfire"]
MODEL_ID = "fema_nri_v120"
HIGH_PCTL, MEDIUM_PCTL = 0.80, 0.50


def decode_rate(code: str) -> float:
    """Bundled log code -> annual loss rate. code = round(10 * (log10(rate) + 8))."""
    return 10 ** (int(code) / 10 - 8) if code not in ("", None) else 0.0


@lru_cache(maxsize=1)
def table() -> dict[str, dict]:
    out = {}
    with open(DATA / "nri_counties_v120.csv") as f:
        for r in csv.DictReader(f):
            rates = {k: decode_rate(r[f"{k}_lr"]) for k in FIELDS}
            out[r["stcofips"]] = {"ratings": {k: r[k] for k in FIELDS},
                                  "rates": {"hurricane": rates["hurricane"],
                                            "flood": rates["inland_flood"] + rates["coastal_flood"],
                                            "wildfire": rates["wildfire"]},
                                  "raw_rates": rates}
    return out


def ratings() -> dict[str, dict[str, str]]:
    return {k: v["ratings"] for k, v in table().items()}


@lru_cache(maxsize=1)
def thresholds() -> dict[str, tuple[float, float]]:
    """(medium, high) loss rate cut points per hazard, from the national county distribution."""
    out = {}
    for h in ("hurricane", "flood", "wildfire"):
        vals = sorted(v["rates"][h] for v in table().values())
        out[h] = (vals[int(MEDIUM_PCTL * (len(vals) - 1))], vals[int(HIGH_PCTL * (len(vals) - 1))])
    return out


@lru_cache(maxsize=1)
def _sorted_rates() -> dict[str, list[float]]:
    return {h: sorted(v["rates"][h] for v in table().values()) for h in ("hurricane", "flood", "wildfire")}


def percentile(hazard: str, rate: float) -> float:
    import bisect

    vals = _sorted_rates()[hazard]
    return round(100.0 * bisect.bisect_right(vals, rate) / len(vals), 1)


def band_for(hazard: str, rate: float) -> str:
    if rate <= 0:
        return "low"
    medium, high = thresholds()[hazard]
    if rate >= high:
        return "high"
    if rate >= medium:
        return "medium"
    return "low"


@lru_cache(maxsize=1)
def meta() -> dict:
    return json.loads((DATA / "nri_meta.json").read_text())


def rating_text(code: str) -> str:
    return meta()["codes"].get(code, "Unknown")


def county_bands(fips: Optional[str]) -> Optional[dict]:
    if not fips:
        return None
    r = table().get(fips)
    if r is None:
        return None
    rates = r["rates"]
    return {"bands": {h: band_for(h, rates[h]) for h in rates}, "annual_loss_rate": dict(rates),
            "percentile": {h: percentile(h, rates[h]) for h in rates},
            "ratings": {k: rating_text(v) for k, v in r["ratings"].items()}, "county_fips": fips}
