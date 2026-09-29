"""Geocoding.

Offline mode (default) places each asset at its city centroid from a bundled
gazetteer, which is enough for regional hazard bands. Setting
ASSETLENS_ONLINE_GEOCODE=1 tries the free US Census geocoder for street level
coordinates first.
"""
from __future__ import annotations

import csv
import math
import os
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path

from .schema import AssetRecord

DATA = Path(__file__).parent / "data"
CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"


@lru_cache(maxsize=1)
def gazetteer() -> dict[tuple[str, str], tuple[float, float]]:
    with open(DATA / "gazetteer.csv") as f:
        return {(r["city"].lower(), r["state"]): (float(r["lat"]), float(r["lon"])) for r in csv.DictReader(f)}


def known_cities_for_state(state: str) -> list[str]:
    return [c.title() if c != c.lower() else _title(c) for (c, s) in gazetteer() if s == state]


def _title(city: str) -> str:
    # Keep "St. Louis" and similar readable
    return " ".join(w.capitalize() if not w.endswith(".") else w.capitalize() for w in city.split(" "))


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def _census(record: AssetRecord):
    import requests

    line = f"{record.address}, {record.city}, {record.state}"
    try:
        r = requests.get(CENSUS_URL, params={"address": line, "benchmark": "Public_AR_Current", "format": "json"},
                         timeout=10)
        matches = r.json()["result"]["addressMatches"]
        if matches:
            c = matches[0]["coordinates"]
            return c["y"], c["x"]
    except Exception:
        return None
    return None


def geocode(record: AssetRecord) -> AssetRecord:
    gz = gazetteer()
    city = (record.city or "").strip()
    state = (record.state or "").strip().upper() or None
    if not city:
        record.flags.append("geocode_failed")
        return record

    if os.getenv("ASSETLENS_ONLINE_GEOCODE") == "1" and record.address and state:
        hit = _census(record)
        if hit:
            record.lat, record.lon = hit
            record.geocode_method = "census_street"
            return record

    key = (city.lower(), state) if state else None
    if key and key in gz:
        record.lat, record.lon = gz[key]
    elif state:
        options = [c for (c, s) in gz if s == state]
        close = get_close_matches(city.lower(), options, n=1, cutoff=0.8)
        if close:
            record.lat, record.lon = gz[(close[0], state)]
            record.city = _title(close[0])
            record.flags.append("city_fuzzy_match")
        else:
            record.flags.append("geocode_failed")
            return record
    else:
        states = [s for (c, s) in gz if c == city.lower()]
        if len(states) == 1:
            record.state = states[0]
            record.lat, record.lon = gz[(city.lower(), states[0])]
            record.flags.append("state_inferred")
        else:
            record.flags.append("geocode_failed")
            return record
    record.geocode_method = "gazetteer_city_centroid"
    return record
