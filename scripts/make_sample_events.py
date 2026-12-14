"""Write the illustrative sample footprints bundled in assetlens/data/events.

Both are made up for demonstration and labelled illustrative in their
properties: a forecast cone shaped like NHC's (circles of growing radius along
a forecast track, unioned) and a wildfire perimeter.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from shapely.geometry import mapping
from shapely.ops import unary_union

OUT = Path(__file__).resolve().parent.parent / "assetlens" / "data" / "events"


def circle(lat, lon, radius_km, n=48):
    pts = []
    for k in range(n):
        a = 2 * math.pi * k / n
        pts.append((lon + radius_km * math.sin(a) / (111.32 * math.cos(math.radians(lat))),
                    lat + radius_km * math.cos(a) / 110.57))
    from shapely.geometry import Polygon
    return Polygon(pts)


def cone():
    # forecast points (lat, lon, cone radius km) from 0 to 120 hours, Gulf to Tampa Bay and across Florida
    track = [(24.2, -86.6, 30), (25.4, -85.2, 60), (26.6, -83.9, 95), (27.8, -82.6, 135), (29.2, -81.2, 175),
             (30.8, -79.6, 220)]
    shapes = []
    for (a, b) in zip(track, track[1:]):
        for t in [i / 6 for i in range(7)]:
            lat = a[0] + (b[0] - a[0]) * t
            lon = a[1] + (b[1] - a[1]) * t
            r = a[2] + (b[2] - a[2]) * t
            shapes.append(circle(lat, lon, r))
    geom = unary_union(shapes).simplify(0.02)
    return {"type": "Feature", "properties": {
        "id": "sample:gulf_cone", "name": "Illustrative forecast cone, Tampa Bay landfall", "hazard": "hurricane",
        "source": "illustrative sample", "description": "Made-up 5 day forecast cone in the NHC style, for demos. "
        "Load a real cone from NHC with `assetlens event --nhc` or upload a KMZ."},
        "geometry": mapping(geom)}


def fire():
    lobes = [circle(38.52, -122.73, 7), circle(38.47, -122.68, 5), circle(38.56, -122.64, 6)]
    geom = unary_union(lobes).simplify(0.003)
    return {"type": "Feature", "properties": {
        "id": "sample:north_bay_perimeter", "name": "Illustrative fire perimeter, Santa Rosa", "hazard": "wildfire",
        "source": "illustrative sample", "description": "Made-up perimeter for demos. Load current perimeters "
        "from NIFC with `assetlens event --fires` or upload a GeoJSON."},
        "geometry": mapping(geom)}


def _round(c):
    if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
        return [round(c[0], 4), round(c[1], 4)]
    return [_round(x) for x in c]


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, feat in (("illustrative_gulf_cone.geojson", cone()), ("illustrative_fire_perimeter.geojson", fire())):
        feat["geometry"]["coordinates"] = _round(feat["geometry"]["coordinates"])
        (OUT / name).write_text(json.dumps(feat))
        print("wrote", OUT / name)
