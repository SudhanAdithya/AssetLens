"""NOAA HURDAT2 Atlantic best tracks, 1950 to 2015 (bundled).

Two uses:
* hurricane passes: how many hurricanes (64 kt or more) passed within 100 km
  of an asset since 1950, shown next to the FEMA rating as historical context
* storm replay: any storm in the record can be replayed against the register
  as a stress scenario, with its real track and, from 2004 on, its observed
  wind radii
"""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from functools import lru_cache
from typing import Optional

from ..config import DATA

KT_HURRICANE = 64
KT_MAJOR = 96
NM_TO_KM = 1.852


@lru_cache(maxsize=1)
def storms() -> dict[str, dict]:
    out: dict[str, dict] = defaultdict(lambda: {"points": []})
    with open(DATA / "hurdat2_1950_2015.csv") as f:
        for r in csv.DictReader(f):
            s = out[r["storm_id"]]
            s["id"] = r["storm_id"]
            s["name"] = r["name"].title()
            s["year"] = int(r["time"][:4])
            s["points"].append({"time": r["time"], "status": r["status"], "lat": float(r["lat"]),
                                "lon": float(r["lon"]), "wind": int(r["wind_kt"] or 0),
                                "r34_km": float(r["r34_nm"]) * NM_TO_KM if r["r34_nm"] else None,
                                "r64_km": float(r["r64_nm"]) * NM_TO_KM if r["r64_nm"] else None})
    for s in out.values():
        s["max_wind"] = max(p["wind"] for p in s["points"])
        s["category"] = saffir_simpson(s["max_wind"])
    return dict(out)


def saffir_simpson(kt: int) -> int:
    for cat, lo in ((5, 137), (4, 113), (3, 96), (2, 83), (1, 64)):
        if kt >= lo:
            return cat
    return 0


def _densify(points: list[tuple[float, float]], step_km: float = 10.0) -> list[tuple[float, float]]:
    from ..geo import haversine_km

    if len(points) < 2:
        return points
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, int(haversine_km(a, b) // step_km))
        for i in range(1, n + 1):
            t = i / n
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


@lru_cache(maxsize=2)
def _hurricane_segments(min_wind: int = KT_HURRICANE):
    """Densified points along stretches where a storm was at hurricane strength, with storm index."""
    import numpy as np

    lats, lons, ids = [], [], []
    for idx, s in enumerate(storms().values()):
        pts = s["points"]
        for a, b in zip(pts, pts[1:]):
            if a["wind"] >= min_wind and b["wind"] >= min_wind:
                for lat, lon in _densify([(a["lat"], a["lon"]), (b["lat"], b["lon"])]):
                    lats.append(lat)
                    lons.append(lon)
                    ids.append(idx)
    return np.radians(np.array(lats)), np.radians(np.array(lons)), np.array(ids)


def passes_near(lat: float, lon: float, radius_km: float = 100.0, min_wind: int = KT_HURRICANE) -> int:
    """Distinct storms at or above `min_wind` whose track came within `radius_km` (1950-2015)."""
    import numpy as np

    la, lo, ids = _hurricane_segments(min_wind)
    if la.size == 0:
        return 0
    p1, l1 = math.radians(lat), math.radians(lon)
    h = np.sin((la - p1) / 2) ** 2 + math.cos(p1) * np.cos(la) * np.sin((lo - l1) / 2) ** 2
    d = 6371.0 * 2 * np.arcsin(np.sqrt(np.minimum(1.0, h)))
    return int(np.unique(ids[d <= radius_km]).size)


@lru_cache(maxsize=1)
def us_landfalls() -> dict[str, dict]:
    """Storms with a hurricane strength track point over US land (inside a US county), and the peak there."""
    from ..geo import counties

    c = counties()
    out = {}
    for sid, s in storms().items():
        over = [p for p in s["points"] if p["wind"] >= KT_HURRICANE and 24 <= p["lat"] <= 47 and -100 <= p["lon"] <= -66
                and c.lookup(p["lat"], p["lon"]) is not None]
        if over:
            peak = max(over, key=lambda p: p["wind"])
            out[sid] = {"wind": peak["wind"], "category": saffir_simpson(peak["wind"]), "lat": peak["lat"],
                        "lon": peak["lon"]}
    return out


NOTABLE = {"AL182012", "AL092011"}  # Sandy and Irene: weaker at landfall, but defining Northeast events


def catalog(min_category: int = 2, limit: int = 40) -> list[dict]:
    """Storms that hit the US mainland at hurricane strength (category >= min_category over land)."""
    out = []
    for sid, lf in us_landfalls().items():
        if lf["category"] < min_category and sid not in NOTABLE:
            continue
        s = storms()[sid]
        out.append({"id": f"hurdat:{sid}", "name": f"{s['name']} ({s['year']})", "hazard": "hurricane",
                    "source": "NOAA HURDAT2", "year": s["year"], "landfall_category": lf["category"],
                    "description": f"Replay of the observed track of {s['name']} {s['year']}: category "
                                   f"{lf['category']} over US land ({lf['wind']} kt), peak {s['max_wind']} kt. Wind "
                                   f"zones from observed radii where available; damage ratios are illustrative."})
    out.sort(key=lambda e: (-e["year"], e["name"]))
    return out[:limit]


def find_storm(query: str) -> Optional[dict]:
    """Look up a storm by id (AL122005) or name and year ('Katrina 2005')."""
    q = query.strip().lower().replace("hurdat:", "")
    all_storms = storms()
    for sid, s in all_storms.items():
        if sid.lower() == q:
            return s
    parts = q.replace("(", " ").replace(")", " ").split()
    year = next((int(p) for p in parts if p.isdigit() and len(p) == 4), None)
    name = " ".join(p for p in parts if not p.isdigit())
    for s in all_storms.values():
        if s["name"].lower() == name and (year is None or s["year"] == year):
            return s
    return None


def _stretches(points: list[dict], min_wind: int) -> list[list[list[float]]]:
    """Contiguous parts of a track where the storm was at or above `min_wind`."""
    out, cur = [], []
    for p in points:
        if p["wind"] >= min_wind:
            cur.append([p["lat"], p["lon"]])
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _typical_radius(points: list[dict], key: str, min_wind: int, default: float, cap: float) -> float:
    near = [p[key] for p in points if p[key] and p["wind"] >= min_wind and 24 <= p["lat"] <= 47 and p["lon"] >= -100]
    if not near:
        return default
    near.sort()
    return round(min(cap, near[len(near) // 2]), 0)


def storm_event(storm: dict) -> dict:
    """An event for a historical storm: wind zones follow only the stretches of track at that strength."""
    pts = storm["points"]
    major = storm["max_wind"] >= KT_MAJOR
    hf = _typical_radius(pts, "r64_km", KT_HURRICANE, 60.0 if major else 40.0, 150.0)
    ts = _typical_radius(pts, "r34_km", 34, 180.0, 300.0)
    return {
        "id": f"hurdat:{storm['id']}", "name": f"{storm['name']} ({storm['year']})", "hazard": "hurricane",
        "source": "NOAA HURDAT2", "illustrative_ratios": True,
        "description": f"Observed track of {storm['name']} {storm['year']} (peak {storm['max_wind']} kt, "
                       f"category {storm['category']}). Wind zones follow the parts of the track where winds "
                       f"were at that strength; radii from observed wind radii where recorded.",
        "track": [[p["lat"], p["lon"]] for p in pts],
        "zones": [
            {"name": "hurricane force winds", "radius_km": hf, "damage_ratio": 0.15 if major else 0.08,
             "tracks": _stretches(pts, KT_HURRICANE)},
            {"name": "tropical storm winds", "radius_km": ts, "damage_ratio": 0.02,
             "tracks": _stretches(pts, 34)},
        ],
    }
