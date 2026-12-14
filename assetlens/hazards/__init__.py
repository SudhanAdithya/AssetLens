"""Hazard layers.

AssetLens does not model hazards; it links a located asset register to public
hazard data. Providers:

  nri           FEMA National Risk Index v1.20 county ratings (bundled, default)
                for hurricane, inland plus coastal flood and wildfire, with
                FEMA's building expected annual loss rates per rating class
  illustrative  the v0 distance and state rules, kept for comparison
  nfhl          optional online overlay (ASSETLENS_ONLINE_HAZARDS=1): the FEMA
                National Flood Hazard Layer flood zone at street level points

Every provider returns a band per hazard: high, medium, low or unknown.
"""
from __future__ import annotations

HAZARDS = ["hurricane", "flood", "wildfire"]
BANDS = ["high", "medium", "low", "unknown"]
BAND_ORDER = {"unknown": -1, "low": 0, "medium": 1, "high": 2}


def worst(*bands: str) -> str:
    known = [b for b in bands if b != "unknown"]
    if not known:
        return "unknown"
    return max(known, key=lambda b: BAND_ORDER[b])
