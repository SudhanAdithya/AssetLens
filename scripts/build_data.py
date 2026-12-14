"""Rebuild the reference data bundled in assetlens/data from public sources.

Everything AssetLens ships for offline use is derived here, so the provenance
of each file is reproducible:

  us_counties.geojson   US county polygons (Census 2010 cartographic boundaries,
                        via github.com/plotly/datasets), simplified to ~1 km
  states.json           state centroids and bounding boxes, from the counties
  hurdat2_1950_2015.csv NOAA HURDAT2 Atlantic best tracks 1950-2015 (cleaned CSV
                        via github.com/residentmario/hurdat2), US region only
  gazetteer.csv         US places with population >= 15,000 (GeoNames, CC BY 4.0,
                        via the geonamescache package) merged with the hand
                        curated city list that shipped with v0
  nri_counties_v120.csv FEMA National Risk Index v1.20 (December 2025) county
                        ratings and expected annual building loss rates
                        (EALB / EXPB, as a 2 digit log code) for hurricane,
                        inland flood, coastal flood and wildfire. Pass
                        --nri-csv with the official NRI_Table_Counties.csv to
                        rebuild it and nri_meta.json.

Usage:
  python scripts/build_data.py                      # download inputs into var/raw
  python scripts/build_data.py --raw /path/to/raw   # use files already on disk
  python scripts/build_data.py --nri-csv NRI_Table_Counties.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "assetlens" / "data"

COUNTIES_URL = "https://raw.githubusercontent.com/plotly/datasets/master/geojson-counties-fips.json"
HURDAT_URL = "https://raw.githubusercontent.com/residentmario/hurdat2/master/data/atlantic_storms.csv"

STATE_FIPS = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC",
    "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT",
    "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY",
}

# NRI rating text <-> one letter code used in the bundled file
RATING_CODES = {
    "Very High": "V", "Relatively High": "H", "Relatively Moderate": "M", "Relatively Low": "L",
    "Very Low": "v", "No Rating": "0", "Not Applicable": "-", "Insufficient Data": "?",
}
NRI_HAZARDS = {"hurricane": "HRCN", "inland_flood": "IFLD", "coastal_flood": "CFLD", "wildfire": "WFIR"}


def _fetch(url: str, dest: Path) -> Path:
    if dest.exists():
        return dest
    import requests

    print("downloading", url)
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)
    return dest


# --------------------------------------------------------------------- counties

def build_counties(raw: Path) -> None:
    from shapely.geometry import mapping, shape

    src = json.loads(_fetch(COUNTIES_URL, raw / "counties.json").read_text())
    feats = []
    by_state: dict[str, list] = defaultdict(list)
    for f in src["features"]:
        fips = f["id"]
        st = STATE_FIPS.get(fips[:2])
        if st is None:  # Puerto Rico and other territories are out of v1 scope
            continue
        geom = shape(f["geometry"]).simplify(0.01, preserve_topology=True)
        if geom.is_empty:
            continue
        by_state[st].append(geom)
        g = mapping(geom)
        g["coordinates"] = _round(g["coordinates"])
        feats.append({"type": "Feature", "id": fips,
                      "properties": {"fips": fips, "name": f["properties"]["NAME"], "state": st},
                      "geometry": g})
    out = {"type": "FeatureCollection",
           "_source": "US Census 2010 county boundaries via github.com/plotly/datasets, simplified to 0.01 deg",
           "features": feats}
    (DATA / "us_counties.geojson").write_text(json.dumps(out, separators=(",", ":")))
    print("us_counties.geojson", len(feats), "counties")

    from shapely.ops import unary_union

    states = {}
    for st, geoms in sorted(by_state.items()):
        u = unary_union(geoms)
        c = u.representative_point() if st in {"FL", "MI", "LA", "MD", "HI", "AK"} else u.centroid
        minx, miny, maxx, maxy = u.bounds
        states[st] = {"lat": round(c.y, 4), "lon": round(c.x, 4), "bbox": [round(miny, 3), round(minx, 3),
                                                                           round(maxy, 3), round(maxx, 3)]}
    (DATA / "states.json").write_text(json.dumps(states, indent=0))
    print("states.json", len(states), "states")
    outline = {"type": "FeatureCollection", "_source": "dissolved from us_counties.geojson, simplified 0.02 deg",
               "features": []}
    for st, geoms in sorted(by_state.items()):
        g = mapping(unary_union(geoms).simplify(0.02, preserve_topology=True))
        g["coordinates"] = _round(g["coordinates"])
        outline["features"].append({"type": "Feature", "id": st, "properties": {"state": st}, "geometry": g})
    (DATA / "us_states.geojson").write_text(json.dumps(outline, separators=(",", ":")))
    print("us_states.geojson", len(outline["features"]), "states")


def _round(coords):
    if isinstance(coords, (list, tuple)) and coords and isinstance(coords[0], (int, float)):
        return [round(coords[0], 4), round(coords[1], 4)]
    return [_round(c) for c in coords]


# --------------------------------------------------------------------- HURDAT2

def build_hurdat(raw: Path) -> None:
    src = _fetch(HURDAT_URL, raw / "atlantic_storms.csv")
    rows = list(csv.DictReader(open(src)))
    by_storm: dict[str, list] = defaultdict(list)
    for r in rows:
        if int(r["date"][:4]) < 1950:
            continue
        by_storm[r["id"]].append(r)
    keep = []
    for sid, pts in by_storm.items():
        near_us = any(17 <= float(p["latitude"]) <= 50 and -110 <= float(p["longitude"]) <= -60 and
                      p["status_of_system"].strip() in {"HU", "TS"} for p in pts)
        if near_us:
            keep.append(sid)
    with open(DATA / "hurdat2_1950_2015.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["storm_id", "name", "time", "status", "lat", "lon", "wind_kt", "r34_nm", "r64_nm"])
        for sid in sorted(keep, key=lambda s: (s[4:], s[2:4])):
            for p in by_storm[sid]:
                r34 = [p[f"34_kt_{q}"] for q in ("ne", "se", "sw", "nw")]
                r64 = [p[f"64_kt_{q}"] for q in ("ne", "se", "sw", "nw")]
                w.writerow([sid, p["name"].strip(), p["date"][:16], p["status_of_system"].strip(),
                            p["latitude"], p["longitude"], p["maximum_sustained_wind_knots"],
                            _max_radius(r34), _max_radius(r64)])
    print("hurdat2_1950_2015.csv", len(keep), "storms")


def _max_radius(vals) -> str:
    nums = [int(v) for v in vals if v not in ("", None) and int(v) > 0]
    return str(max(nums)) if nums else ""


# --------------------------------------------------------------------- gazetteer

def build_gazetteer() -> None:
    import geonamescache

    path = DATA / "gazetteer.csv"
    existing = list(csv.DictReader(open(path)))
    seen = {(r["city"].lower(), r["state"]) for r in existing}
    rows = [dict(r, population=r.get("population") or "") for r in existing]
    gc = geonamescache.GeonamesCache(min_city_population=15000)
    added = 0
    for c in sorted(gc.get_cities().values(), key=lambda c: -c["population"]):
        if c["countrycode"] != "US" or c["admin1code"] not in STATE_FIPS.values():
            continue
        name = c["name"]
        if name.endswith(" City") and name[:-5] in {"New York", "Oklahoma", "Kansas", "Salt Lake"}:
            pass  # keep the GeoNames form as an alias; the curated short form already exists for most
        key = (name.lower(), c["admin1code"])
        if key in seen:
            continue
        seen.add(key)
        rows.append({"city": name, "state": c["admin1code"], "lat": f"{c['latitude']:.4f}",
                     "lon": f"{c['longitude']:.4f}", "population": c["population"]})
        added += 1
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["city", "state", "lat", "lon", "population"])
        w.writeheader()
        w.writerows(rows)
    print("gazetteer.csv", len(rows), "places,", added, "added from GeoNames")


# --------------------------------------------------------------------- NRI

def _rate_code(rate: float) -> str:
    """Annual loss rate -> two digit log code: round(10 * (log10(rate) + 8)), clamped to 0..99."""
    import math

    return f"{min(99, max(0, round(10 * (math.log10(rate) + 8)))):02d}"


def build_nri(nri_csv: Path) -> None:
    rows = list(csv.DictReader(open(nri_csv, encoding="utf-8-sig")))
    out = DATA / "nri_counties_v120.csv"
    agg: dict[str, dict[str, list[float]]] = {h: defaultdict(lambda: [0.0, 0.0, 0]) for h in NRI_HAZARDS}
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["stcofips", *NRI_HAZARDS, *[f"{h}_lr" for h in NRI_HAZARDS]])
        for r in sorted(rows, key=lambda r: r["STCOFIPS"]):
            if r["STCOFIPS"][:2] not in STATE_FIPS:
                continue
            codes, rates = [], []
            for name, pre in NRI_HAZARDS.items():
                rating = r.get(f"{pre}_RISKR") or "Not Applicable"
                codes.append(RATING_CODES.get(rating, "?"))
                eal, exp = float(r.get(f"{pre}_EALB") or 0), float(r.get(f"{pre}_EXPB") or 0)
                rates.append(_rate_code(eal / exp) if exp > 0 and eal > 0 else "")
                a = agg[name][rating]
                a[0] += eal
                a[1] += exp
                a[2] += 1
            w.writerow([r["STCOFIPS"], *codes, *rates])
    meta = json.loads((DATA / "nri_meta.json").read_text())
    meta["loss_rate_by_rating"] = {
        h: {rating: {"counties": n, "loss_rate": (e / x) if x else None} for rating, (e, x, n) in d.items()}
        for h, d in agg.items()}
    (DATA / "nri_meta.json").write_text(json.dumps(meta, indent=2))
    print("nri_counties_v120.csv", len(rows), "rows")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(ROOT / "var" / "raw"))
    ap.add_argument("--nri-csv", help="official FEMA NRI_Table_Counties.csv")
    ap.add_argument("--only", choices=["counties", "hurdat", "gazetteer", "nri"])
    args = ap.parse_args()
    raw = Path(args.raw)
    if args.only in (None, "counties"):
        build_counties(raw)
    if args.only in (None, "hurdat"):
        build_hurdat(raw)
    if args.only in (None, "gazetteer"):
        build_gazetteer()
    if args.nri_csv:
        build_nri(Path(args.nri_csv))
    elif args.only == "nri":
        print("--nri-csv is required to rebuild NRI data", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
