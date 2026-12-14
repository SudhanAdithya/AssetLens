"""The v0 illustrative hazard model, kept for comparison with FEMA NRI.

Bands come from distance to a coarse coastline and from the asset's state;
damage ratios are round placeholder numbers. Select it with
ASSETLENS_HAZARD_MODEL=illustrative.
"""
from __future__ import annotations

import json
from functools import lru_cache

from ..config import DATA

MODEL_ID = "illustrative_v0"


@lru_cache(maxsize=1)
def model() -> dict:
    return json.loads((DATA / "illustrative_model.json").read_text())


def _nearest_km(point, coast) -> float:
    from ..geo import haversine_km

    return min(haversine_km(point, tuple(c)) for c in coast)


def _band(distance: float, bands: dict) -> str:
    if distance <= bands["high"]:
        return "high"
    if distance <= bands["medium"]:
        return "medium"
    return "low"


def bands_at(lat: float, lon: float, city: str | None, state: str | None) -> dict[str, str]:
    m = model()
    pt = (lat, lon)
    hurricane = _band(_nearest_km(pt, m["hurricane_coast"]), m["hurricane_bands_km"])
    flood = _band(_nearest_km(pt, m["hurricane_coast"] + m["pacific_coast"]), m["flood_bands_km"])
    if f"{city}, {state}" in m["floodplain_cities"]:
        flood = "high"
    wildfire = m["wildfire_state_bands"].get(state or "", "low")
    return {"hurricane": hurricane, "flood": flood, "wildfire": wildfire}
