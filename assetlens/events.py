"""Event mode: intersect a hazard footprint with the register and raise an alert.

Footprints come from:
* NOAA NHC forecast cones (live via CurrentStorms.json, or a KMZ/KML/GeoJSON file)
* wildfire perimeters (live from the NIFC WFIGS service, or a file)
* NOAA HURDAT2 historical tracks, replayed as stress scenarios
* the bundled illustrative scenarios and sample footprints

A footprint is either a track (a line with wind zones measured as distance from
the track) or a polygon (inside the polygon, plus an optional buffer zone).
Assets placed only at metro or state level are reported as "possibly in path"
when their uncertainty circle touches a zone.

Damage ratios for events are illustrative and labelled so.
"""
from __future__ import annotations

import io
import json
import logging
import math
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree

from .config import DATA
from .geo import haversine_km
from .hazards import hurdat, illustrative
from .schema import AssetRecord

log = logging.getLogger(__name__)

NHC_CURRENT = "https://www.nhc.noaa.gov/CurrentStorms.json"
WFIGS_PERIMETERS = ("https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
                    "WFIGS_Interagency_Perimeters_Current/FeatureServer/0/query")
CONE_ZONES = [{"name": "inside forecast cone", "radius_km": 0, "damage_ratio": 0.08},
              {"name": "within 100 km of cone", "radius_km": 100, "damage_ratio": 0.02}]
FIRE_ZONES = [{"name": "inside fire perimeter", "radius_km": 0, "damage_ratio": 0.25},
              {"name": "within 10 km (evacuation)", "radius_km": 10, "damage_ratio": 0.02}]
EVENT_DIR = DATA / "events"


# ------------------------------------------------------------------ geometry helpers

def _densify(track: list, step_km: float = 10.0) -> list[tuple[float, float]]:
    pts = [tuple(track[0])]
    for a, b in zip(track, track[1:]):
        n = max(1, int(haversine_km(tuple(a), tuple(b)) // step_km))
        for i in range(1, n + 1):
            t = i / n
            pts.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return pts


def _polygon_distance_km(geom: dict, lat: float, lon: float) -> float:
    """0 inside the polygon, else the distance to its edge in km (equirectangular projection at the asset)."""
    import shapely
    from shapely.geometry import Point, shape

    g = shape(geom)
    if g.contains(Point(lon, lat)):
        return 0.0
    k = (111.32 * math.cos(math.radians(lat)), 110.57)
    projected = shapely.transform(g, lambda c: c * k)
    return projected.distance(Point(lon * k[0], lat * k[1]))


# ------------------------------------------------------------------ event definitions

def illustrative_scenarios() -> list[dict]:
    out = []
    for s in illustrative.model()["scenarios"]:
        e = dict(s)
        e["source"] = "illustrative"
        e["illustrative_ratios"] = True
        out.append(e)
    return out


def file_events() -> list[dict]:
    out = []
    for path in sorted(EVENT_DIR.glob("*.geojson")):
        try:
            out.append(load_event(path.read_bytes(), path.name))
        except Exception as exc:  # a broken sample file should not take the API down
            log.warning("could not load %s: %s", path.name, exc)
    return out


def list_scenarios(include_history: bool = True) -> list[dict]:
    items = [dict(e, kind="illustrative") for e in illustrative_scenarios()]
    items += [dict(_meta(e), kind="footprint") for e in file_events()]
    if include_history:
        items += [dict(e, kind="historical") for e in hurdat.catalog(limit=24)]
    return items


def _meta(e: dict) -> dict:
    return {k: e[k] for k in ("id", "name", "hazard", "source", "description") if k in e}


def get_event(event_id: str) -> Optional[dict]:
    if event_id.startswith("hurdat:"):
        storm = hurdat.find_storm(event_id)
        return hurdat.storm_event(storm) if storm else None
    for e in illustrative_scenarios() + file_events():
        if e["id"] == event_id:
            return e
    return None


def _geometries(obj: dict) -> list[dict]:
    t = obj.get("type")
    if t == "FeatureCollection":
        return [g for f in obj.get("features", []) for g in _geometries(f)]
    if t == "Feature":
        return _geometries(obj.get("geometry") or {})
    if t == "GeometryCollection":
        return [g for sub in obj.get("geometries", []) for g in _geometries(sub)]
    return [obj] if t in {"Polygon", "MultiPolygon", "LineString", "MultiLineString", "Point"} else []


def _kml_geometries(kml: bytes) -> list[dict]:
    root = ElementTree.fromstring(kml)
    out = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "Polygon":
            rings = []
            for c in el.iter():
                if c.tag.split("}")[-1] == "coordinates" and c.text:
                    rings.append([[float(x) for x in pt.split(",")[:2]] for pt in c.text.split()])
            if rings:
                out.append({"type": "Polygon", "coordinates": rings})
        elif tag == "LineString":
            for c in el.iter():
                if c.tag.split("}")[-1] == "coordinates" and c.text:
                    out.append({"type": "LineString",
                                "coordinates": [[float(x) for x in pt.split(",")[:2]] for pt in c.text.split()]})
    return out


def load_event(data: bytes, filename: str, name: Optional[str] = None, hazard: Optional[str] = None) -> dict:
    """Build an event from an uploaded GeoJSON, KML or KMZ footprint."""
    lower = filename.lower()
    props: dict = {}
    if lower.endswith(".kmz"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            kml_name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
            geoms = _kml_geometries(z.read(kml_name))
    elif lower.endswith(".kml"):
        geoms = _kml_geometries(data)
    else:
        obj = json.loads(data)
        geoms = _geometries(obj)
        props = obj.get("properties") or (obj.get("features") or [{}])[0].get("properties") or {}
    if not geoms:
        raise ValueError("no polygon or line found in the footprint file")
    polys = [g for g in geoms if g["type"] in {"Polygon", "MultiPolygon"}]
    hazard = hazard or props.get("hazard") or ("wildfire" if re.search(r"fire|perimeter", lower) else "hurricane")
    stem = re.sub(r"\.(geo)?json$|\.kmz$|\.kml$", "", Path(filename).name)
    event = {"id": props.get("id") or f"file:{stem}", "name": name or props.get("name") or stem.replace("_", " "),
             "hazard": hazard, "source": props.get("source") or "uploaded footprint",
             "description": props.get("description") or f"Footprint from {filename}",
             "illustrative_ratios": True}
    if polys:
        if len(polys) == 1:
            geom = polys[0]
        else:
            coords = []
            for p in polys:
                coords += p["coordinates"] if p["type"] == "MultiPolygon" else [p["coordinates"]]
            geom = {"type": "MultiPolygon", "coordinates": coords}
        event["polygon"] = geom
        event["zones"] = props.get("zones") or (FIRE_ZONES if hazard == "wildfire" else CONE_ZONES)
    else:
        line = next(g for g in geoms if g["type"] in {"LineString", "MultiLineString", "Point"})
        coords = line["coordinates"] if line["type"] != "MultiLineString" else line["coordinates"][0]
        if line["type"] == "Point":
            coords = [coords]
        event["track"] = [[c[1], c[0]] for c in coords]
        event["zones"] = props.get("zones") or illustrative.model()["scenarios"][0]["zones"]
    return event


# ------------------------------------------------------------------ running an event

def _zone_distance(event: dict, zone: dict, lat: float, lon: float, cache: dict) -> float:
    """Distance (km) from a point to the part of the footprint a zone is measured from."""
    if zone.get("tracks") is not None:
        key = id(zone)
        if key not in cache:
            cache[key] = [p for t in zone["tracks"] for p in _densify(t)] if zone["tracks"] else []
        pts = cache[key]
        return min((haversine_km((lat, lon), p) for p in pts), default=float("inf"))
    if event.get("track"):
        if "track" not in cache:
            cache["track"] = _densify(event["track"])
        return min(haversine_km((lat, lon), p) for p in cache["track"])
    return _polygon_distance_km(event["polygon"], lat, lon)


def run_event(event: dict, records: list[AssetRecord]) -> dict:
    zones = sorted(event["zones"], key=lambda z: z["radius_km"])
    cache: dict = {}
    hits, possible = [], []
    for r in records:
        if r.status != "accepted" or r.lat is None or r.lon is None:
            continue
        uncertainty = (r.location_radius_km or 0.0) if (r.location_radius_km or 0) > 15 else 0.0
        zone = maybe = None
        d = float("inf")
        for z in zones:
            dz = _zone_distance(event, z, r.lat, r.lon, cache)
            d = min(d, dz)
            if dz <= z["radius_km"]:
                zone, d = z, dz
                break
            if maybe is None and dz - uncertainty <= z["radius_km"]:
                maybe = z
        if zone is None and maybe is None:
            continue
        z = zone or maybe
        share = r.fund_share_usd or 0.0
        item = {"asset_id": r.asset_id, "asset_name": r.asset_name, "fund_name": r.fund_name, "city": r.city,
                "state": r.state, "lat": r.lat, "lon": r.lon, "distance_km": round(d, 1), "zone": z["name"],
                "fund_share_usd": share, "loss_usd": share * z["damage_ratio"],
                "location_precision": r.location_precision, "possible": zone is None}
        (hits if zone else possible).append(item)
    hits.sort(key=lambda h: h["loss_usd"], reverse=True)
    possible.sort(key=lambda h: h["fund_share_usd"], reverse=True)
    return {
        "scenario": {k: v for k, v in event.items()},
        "assets_in_path": len(hits),
        "value_in_path_usd": sum(h["fund_share_usd"] for h in hits),
        "estimated_loss_usd": sum(h["loss_usd"] for h in hits),
        "possibly_in_path": len(possible),
        "possible_value_usd": sum(h["fund_share_usd"] for h in possible),
        "hits": hits,
        "possible": possible,
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def run_scenario(scenario_id: str, records: list[AssetRecord]) -> dict:
    event = get_event(scenario_id)
    if event is None:
        raise KeyError(scenario_id)
    return run_event(event, records)


# ------------------------------------------------------------------ live feeds

def fetch_nhc_cones(session=None) -> list[dict]:
    """Forecast cones for every active NHC storm (Atlantic and Pacific)."""
    import requests

    s = session or requests
    r = s.get(NHC_CURRENT, timeout=30)
    r.raise_for_status()
    events = []
    for storm in r.json().get("activeStorms", []):
        cone = (storm.get("trackCone") or {}).get("kmzFile")
        if not cone:
            continue
        k = s.get(cone, timeout=60)
        k.raise_for_status()
        e = load_event(k.content, f"{storm.get('id', 'storm')}_cone.kmz",
                       name=f"{storm.get('classification', '')} {storm.get('name', '')} forecast cone".strip(),
                       hazard="hurricane")
        e["id"] = f"nhc:{storm.get('id')}:{(storm.get('trackCone') or {}).get('advNum', '')}"
        e["source"] = "NOAA NHC (live)"
        e["description"] = (f"NHC cone of uncertainty, advisory {(storm.get('trackCone') or {}).get('advNum')}, "
                            f"issued {(storm.get('trackCone') or {}).get('issuance')}. Intensity "
                            f"{storm.get('intensity')} kt.")
        events.append(e)
    return events


def fetch_fire_perimeters(bbox: Optional[tuple[float, float, float, float]] = None, session=None,
                          min_acres: float = 1000) -> list[dict]:
    """Current wildfire perimeters from the NIFC WFIGS service, optionally within a lat/lon bbox."""
    import requests

    s = session or requests
    params = {"where": f"attr_IncidentSize >= {min_acres}", "outFields": "poly_IncidentName,attr_IncidentSize",
              "f": "geojson", "outSR": 4326}
    if bbox:
        south, west, north, east = bbox
        params.update({"geometry": f"{west},{south},{east},{north}", "geometryType": "esriGeometryEnvelope",
                       "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"})
    r = s.get(WFIGS_PERIMETERS, params=params, timeout=60)
    r.raise_for_status()
    events = []
    for f in r.json().get("features", []):
        p = f.get("properties") or {}
        name = p.get("poly_IncidentName") or "wildfire"
        e = load_event(json.dumps(f).encode(), f"{name}_perimeter.geojson", name=f"{name} fire perimeter",
                       hazard="wildfire")
        e["id"] = f"nifc:{re.sub(r'[^a-z0-9]+', '-', name.lower())}"
        e["source"] = "NIFC WFIGS (live)"
        e["description"] = f"Current perimeter, {p.get('attr_IncidentSize') or 'unknown'} acres."
        events.append(e)
    return events


# ------------------------------------------------------------------ alerts

def make_alert(result: dict, top: int = 8) -> dict:
    sc = result["scenario"]
    lines = [f"*{sc['name']}* ({sc.get('source', '')})",
             f"{result['assets_in_path']} assets in path, ${result['value_in_path_usd'] / 1e6:,.1f}m fund share "
             f"exposed, ${result['estimated_loss_usd'] / 1e6:,.1f}m illustrative loss."]
    if result.get("possibly_in_path"):
        lines.append(f"{result['possibly_in_path']} more assets with vague locations could be in path "
                     f"(${result['possible_value_usd'] / 1e6:,.1f}m).")
    for i, h in enumerate(result["hits"][:top], 1):
        lines.append(f"{i}. {h['asset_name']} ({h['city']}, {h['state']}), {h['zone']}, "
                     f"${h['fund_share_usd'] / 1e6:,.1f}m")
    return {"event_id": sc["id"], "event_name": sc["name"], "created_at": result.get("run_at"),
            "assets_in_path": result["assets_in_path"], "value_in_path_usd": result["value_in_path_usd"],
            "estimated_loss_usd": result["estimated_loss_usd"], "text": "\n".join(lines),
            "asset_ids": [h["asset_id"] for h in result["hits"]]}


def post_webhook(url: str, alert: dict, session=None) -> int:
    """Post an alert to a Slack compatible incoming webhook. Returns the HTTP status."""
    import requests

    s = session or requests
    r = s.post(url, json={"text": alert["text"]}, timeout=15)
    return r.status_code


def run_event_on_store(store, event: dict, records: Optional[list[AssetRecord]] = None) -> dict:
    """Run an event against the register. With PostGIS, candidates are pre-filtered in the database
    (ST_DWithin on a GiST index) before the exact zoning above; the result is the same either way."""
    if records is None:
        from .risk import current_only

        records = [r for r in current_only(store.load_assets()) if r.status == "accepted"]
    if getattr(store, "spatial", False) and records:
        from .store import event_wkt

        reach = max(z["radius_km"] for z in event["zones"])
        slack = max([r.location_radius_km or 0 for r in records if (r.location_radius_km or 0) > 15] + [0])
        ids = store.candidates_near(event_wkt(event), reach + slack + 1.0)
        if ids is not None:
            records = [r for r in records if r.asset_id in ids]
    result = run_event(event, records)
    result["prefilter"] = "postgis" if getattr(store, "spatial", False) else "python"
    return result
