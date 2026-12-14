"""Geocoding and county lookup.

Order of attempts, per the design doc:

1. Online (ASSETLENS_ONLINE_GEOCODE=1, street addresses only): the free US
   Census geocoder, then Nominatim as a fallback. A hit is accepted only if the
   returned city and state match the extracted ones; the match score is kept.
2. Offline: the bundled gazetteer (GeoNames places over 15,000 people plus a
   curated list) gives a city centroid. Misspelled cities are corrected by
   fuzzy match within the state.
3. Metro and state level assets get a centroid plus an uncertainty radius, so
   their risk is reported as a range rather than a point.

Every placed asset is then assigned its county (FIPS) by point in polygon
against the bundled county boundaries; the FEMA National Risk Index ratings
are keyed by county.
"""
from __future__ import annotations

import csv
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from difflib import SequenceMatcher, get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .config import DATA
from .states import normalize_state
from .schema import AssetRecord

log = logging.getLogger(__name__)

CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
CITY_RADIUS_KM = 8.0
METRO_RADIUS_KM = 45.0
LARGE_METROS = {("new york", "NY"): 70, ("los angeles", "CA"): 70, ("chicago", "IL"): 65, ("dallas", "TX"): 65,
                ("houston", "TX"): 65, ("atlanta", "GA"): 60, ("phoenix", "AZ"): 60, ("washington", "DC"): 55,
                ("philadelphia", "PA"): 55, ("miami", "FL"): 60, ("boston", "MA"): 50, ("san francisco", "CA"): 55,
                ("seattle", "WA"): 50, ("denver", "CO"): 45, ("minneapolis", "MN"): 45}
METRO_ALIASES = {"dallas-fort worth": ("Dallas", "TX"), "dfw": ("Dallas", "TX"), "twin cities": ("Minneapolis", "MN"),
                 "bay area": ("San Francisco", "CA"), "inland empire": ("Riverside", "CA"),
                 "tampa bay": ("Tampa", "FL"), "south florida": ("Miami", "FL"), "research triangle": ("Raleigh", "NC"),
                 "greater boston": ("Boston", "MA"), "new york city": ("New York", "NY"),
                 "washington, d.c.": ("Washington", "DC"), "washington dc": ("Washington", "DC")}

# Census 2010 county FIPS that no longer exist in NRI v1.20: Connecticut's counties were replaced by
# planning regions in 2022 (mapped here to the region holding most of the old county), plus renames.
COUNTY_CROSSWALK = {"09001": "09190", "09003": "09110", "09005": "09160", "09007": "09130", "09009": "09170",
                    "09011": "09180", "09013": "09110", "09015": "09150", "46113": "46102", "02270": "02158",
                    "51515": "51019", "02261": "02063"}


# ------------------------------------------------------------------ reference data

@lru_cache(maxsize=1)
def _places() -> dict[tuple[str, str], tuple[float, float, int]]:
    out: dict[tuple[str, str], tuple[float, float, int]] = {}
    with open(DATA / "gazetteer.csv") as f:
        for r in csv.DictReader(f):
            key = (r["city"].lower(), r["state"])
            if key not in out:
                out[key] = (float(r["lat"]), float(r["lon"]), int(r.get("population") or 0))
    return out


def gazetteer() -> dict[tuple[str, str], tuple[float, float]]:
    return {k: (v[0], v[1]) for k, v in _places().items()}


@lru_cache(maxsize=1)
def states() -> dict[str, dict]:
    return json.loads((DATA / "states.json").read_text())


def _title(city: str) -> str:
    return " ".join(w if w.isupper() else w.capitalize() for w in city.split(" "))


@lru_cache(maxsize=64)
def known_cities_for_state(state: str) -> list[str]:
    return [_title(c) for (c, s) in _places() if s == state]


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


# ------------------------------------------------------------------ counties

class _Counties:
    def __init__(self):
        from shapely import STRtree
        from shapely.geometry import shape

        gj = json.loads((DATA / "us_counties.geojson").read_text())
        self.fips = [f["properties"]["fips"] for f in gj["features"]]
        self.names = [f["properties"]["name"] for f in gj["features"]]
        self.geoms = [shape(f["geometry"]) for f in gj["features"]]
        self.tree = STRtree(self.geoms)

    def lookup(self, lat: float, lon: float) -> Optional[tuple[str, str]]:
        from shapely.geometry import Point

        pt = Point(lon, lat)
        for i in self.tree.query(pt, predicate="intersects"):
            return self.fips[int(i)], self.names[int(i)]
        # coastal points can fall just outside a simplified boundary: take the nearest county within ~5 km
        i = self.tree.nearest(pt)
        if i is not None and self.geoms[int(i)].distance(pt) < 0.05:
            return self.fips[int(i)], self.names[int(i)]
        return None


@lru_cache(maxsize=1)
def counties() -> _Counties:
    return _Counties()


def county_for(lat: float, lon: float) -> tuple[Optional[str], Optional[str], bool]:
    """(NRI county FIPS, county name, crosswalked?) for a point."""
    hit = counties().lookup(lat, lon)
    if hit is None:
        return None, None, False
    fips, name = hit
    if fips in COUNTY_CROSSWALK:
        return COUNTY_CROSSWALK[fips], name, True
    return fips, name, False


# ------------------------------------------------------------------ cache

class GeocodeCache:
    def __init__(self, path: str | Path = "var/geocode_cache.sqlite"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._con() as con:
            con.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, body TEXT, at REAL)")

    def _con(self):
        return sqlite3.connect(self.path)

    def get(self, key: str) -> Optional[dict]:
        with self._lock, self._con() as con:
            row = con.execute("SELECT body FROM cache WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, value: Optional[dict]) -> None:
        with self._lock, self._con() as con:
            con.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (key, json.dumps(value), time.time()))


@lru_cache(maxsize=1)
def _cache() -> GeocodeCache:
    return GeocodeCache(os.getenv("ASSETLENS_GEOCODE_CACHE", "var/geocode_cache.sqlite"))


# ------------------------------------------------------------------ online geocoders

def _same_place(a: Optional[str], b: Optional[str]) -> float:
    a, b = re.sub(r"[^a-z]", "", (a or "").lower()), re.sub(r"[^a-z]", "", (b or "").lower())
    if not a or not b:
        return 0.0
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def census_geocode(address: str, city: str, state: str, session=None) -> Optional[dict]:
    import requests

    s = session or requests
    r = s.get(CENSUS_URL, params={"address": f"{address}, {city}, {state}", "benchmark": "Public_AR_Current",
                                  "format": "json"}, timeout=15)
    r.raise_for_status()
    matches = r.json().get("result", {}).get("addressMatches", [])
    if not matches:
        return None
    m = matches[0]
    comp = m.get("addressComponents", {})
    return {"lat": float(m["coordinates"]["y"]), "lon": float(m["coordinates"]["x"]),
            "city": comp.get("city"), "state": comp.get("state"), "zip": comp.get("zip"),
            "matched": m.get("matchedAddress"), "source": "census"}


def nominatim_geocode(address: str, city: str, state: str, session=None) -> Optional[dict]:
    import requests

    s = session or requests
    agent = os.getenv("ASSETLENS_NOMINATIM_UA", "AssetLens/1.0 (set ASSETLENS_NOMINATIM_UA to your contact)")
    r = s.get(NOMINATIM_URL, params={"street": address, "city": city, "state": state, "country": "USA",
                                     "format": "jsonv2", "addressdetails": 1, "limit": 1},
              headers={"User-Agent": agent}, timeout=15)
    r.raise_for_status()
    hits = r.json()
    if not hits:
        return None
    h = hits[0]
    ad = h.get("address", {})
    iso = ad.get("ISO3166-2-lvl4", "")
    return {"lat": float(h["lat"]), "lon": float(h["lon"]),
            "city": ad.get("city") or ad.get("town") or ad.get("village") or ad.get("hamlet"),
            "state": iso.split("-")[-1] if iso.startswith("US-") else normalize_state(ad.get("state")),
            "zip": ad.get("postcode"), "matched": h.get("display_name"), "source": "nominatim",
            "importance": h.get("importance")}


def online_geocode(record: AssetRecord, session=None) -> Optional[dict]:
    """Try Census then Nominatim; accept a hit only if city and state agree with the record."""
    if not (record.address and record.city and record.state):
        return None
    key = f"{record.address}|{record.city}|{record.state}".lower()
    cache = _cache()
    cached = cache.get(key)
    if cached is not None:
        return cached or None
    result = None
    for fn in (census_geocode, nominatim_geocode):
        try:
            hit = fn(record.address, record.city, record.state, session=session)
        except Exception as exc:  # network, rate limit, bad JSON
            log.info("%s failed for %s: %s", fn.__name__, key, exc)
            continue
        if not hit:
            continue
        city_score = _same_place(hit.get("city"), record.city)
        state_ok = (hit.get("state") or "").upper() == record.state.upper()
        if state_ok and city_score >= 0.85:
            hit["score"] = round(city_score, 3)
            result = hit
            break
        log.info("rejected %s hit for %s: returned %s, %s", hit["source"], key, hit.get("city"), hit.get("state"))
    cache.put(key, result or {})
    return result


# ------------------------------------------------------------------ main entry

def _infer_state(city: str) -> Optional[str]:
    cands = sorted(((v[2], s) for (c, s), v in _places().items() if c == city.lower()), reverse=True)
    if len(cands) == 1:
        return cands[0][1]
    if len(cands) > 1 and cands[0][0] > 5 * max(1, cands[1][0]):
        return cands[0][1]  # e.g. Boise, ID dwarfs any other Boise
    return None


def _place(city: str, state: Optional[str], record: AssetRecord) -> Optional[tuple[float, float]]:
    places = _places()
    if state and (city.lower(), state) in places:
        v = places[(city.lower(), state)]
        return v[0], v[1]
    if state:
        options = [c for (c, s) in places if s == state]
        close = get_close_matches(city.lower(), options, n=1, cutoff=0.8)
        if close:
            record.city = _title(close[0])
            record.add_flag("city_fuzzy_match")
            v = places[(close[0], state)]
            return v[0], v[1]
        return None
    inferred = _infer_state(city)
    if inferred:
        record.state = inferred
        record.add_flag("state_inferred")
        v = places[(city.lower(), inferred)]
        return v[0], v[1]
    return None


def geocode(record: AssetRecord, online: Optional[bool] = None, session=None) -> AssetRecord:
    if online is None:
        online = os.getenv("ASSETLENS_ONLINE_GEOCODE") == "1"
    city = (record.city or "").strip()
    state = normalize_state(record.state) if record.state else None
    if state:
        record.state = state

    if record.location_precision == "state" or (not city and state):
        st = states().get(state or "")
        if not st:
            record.add_flag("geocode_failed")
            return record
        record.lat, record.lon = st["lat"], st["lon"]
        b = st["bbox"]
        record.location_radius_km = round(0.5 * haversine_km((b[0], b[1]), (b[2], b[3])), 1)
        record.geocode_method = "state_centroid"
        _attach_county(record)
        return record

    if not city:
        record.add_flag("geocode_failed")
        return record

    if record.location_precision == "metro":
        alias = METRO_ALIASES.get(city.lower())
        if alias:
            city, state = alias[0], state or alias[1]
            record.city, record.state = city, state
        pt = _place(city, state, record)
        if not pt:
            record.add_flag("geocode_failed")
            return record
        record.lat, record.lon = pt
        record.location_radius_km = float(LARGE_METROS.get((city.lower(), record.state), METRO_RADIUS_KM))
        record.geocode_method = "metro_centroid"
        _attach_county(record)
        return record

    if online and record.address and state:
        hit = online_geocode(record, session=session)
        if hit:
            record.lat, record.lon = hit["lat"], hit["lon"]
            record.geocode_method = f"{hit['source']}_street"
            record.geocode_score = hit.get("score")
            record.location_radius_km = 0.1
            if hit.get("zip") and not record.zip:
                record.zip = str(hit["zip"])[:5]
            _attach_county(record)
            return record
        record.add_flag("geocode_city_centroid_fallback")

    pt = _place(city, state, record)
    if not pt:
        record.add_flag("geocode_failed")
        return record
    record.lat, record.lon = pt
    record.location_radius_km = CITY_RADIUS_KM
    record.geocode_method = "gazetteer_city_centroid"
    record.geocode_score = 1.0 if "city_fuzzy_match" not in record.flags else 0.8
    _attach_county(record)
    return record


def _attach_county(record: AssetRecord) -> None:
    if record.lat is None or record.lon is None:
        return
    fips, _, _ = county_for(record.lat, record.lon)
    record.county_fips = fips
