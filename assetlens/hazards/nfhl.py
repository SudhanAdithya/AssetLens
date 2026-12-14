"""Optional online overlay: FEMA National Flood Hazard Layer flood zone at a point.

Enabled with ASSETLENS_ONLINE_HAZARDS=1, for street level assets only. Zones:

  A, AE, AH, AO, AR, A99, V, VE (1% annual chance, the "100 year" floodplain) -> high
  X shaded / B (0.2% annual chance, "500 year")                               -> medium
  X unshaded / C (minimal)                                                    -> low
  D (undetermined) or no polygon                                              -> no override

Results are cached in the geocode cache so a register is only queried once.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

log = logging.getLogger(__name__)

NFHL_URL = os.getenv("ASSETLENS_NFHL_URL",
                     "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query")


def zone_to_band(fld_zone: Optional[str], subtype: Optional[str]) -> Optional[str]:
    z = (fld_zone or "").upper().strip()
    st = (subtype or "").upper()
    if not z or z.startswith("D") or z == "OPEN WATER":
        return None
    if z.startswith("A") or z.startswith("V"):
        return "high"
    if z == "B" or (z == "X" and ("0.2" in st or "500" in st or "LEVEE" in st)):
        return "medium"
    if z in {"X", "C"}:
        return "low"
    return None


def flood_zone(lat: float, lon: float, session=None) -> Optional[dict]:
    from ..geo import _cache

    key = f"nfhl|{lat:.5f}|{lon:.5f}"
    cached = _cache().get(key)
    if cached is not None:
        return cached or None
    import requests

    s = session or requests
    try:
        r = s.get(NFHL_URL, params={"geometry": f"{lon},{lat}", "geometryType": "esriGeometryPoint", "inSR": 4326,
                                    "spatialRel": "esriSpatialRelIntersects",
                                    "outFields": "FLD_ZONE,ZONE_SUBTY,SFHA_TF", "returnGeometry": "false",
                                    "f": "json"}, timeout=20)
        r.raise_for_status()
        feats = r.json().get("features", [])
    except Exception as exc:
        log.info("NFHL query failed at %s,%s: %s", lat, lon, exc)
        return None
    result = None
    if feats:
        a = feats[0].get("attributes", {})
        band = zone_to_band(a.get("FLD_ZONE"), a.get("ZONE_SUBTY"))
        result = {"fld_zone": a.get("FLD_ZONE"), "zone_subtype": a.get("ZONE_SUBTY"), "sfha": a.get("SFHA_TF"),
                  "band": band}
    _cache().put(key, result or {})
    return result
