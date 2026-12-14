"""Event mode: storm replays, footprints from GeoJSON, KML and KMZ, live feeds, alerts and webhooks."""
import io
import json
import zipfile

from assetlens import events
from assetlens.pipeline import process
from tests.conftest import FakeResponse

KML = b"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><Polygon><outerBoundaryIs><LinearRing>
<coordinates>-96.5,28.5 -94.0,28.5 -94.0,31.0 -96.5,31.0 -96.5,28.5</coordinates>
</LinearRing></outerBoundaryIs></Polygon></Placemark></Document></kml>"""


def _kmz(kml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("cone.kml", kml)
    return buf.getvalue()


def _records(corpus):
    out = []
    for n in ("harborline", "cedar_ridge", "northgate"):
        out += process(corpus / f"{n}_2026q2.pdf")[1]
    return out


def test_illustrative_and_historical_scenarios(corpus):
    recs = _records(corpus)
    run = events.run_scenario("gulf_landfall_houston", recs)
    assert run["assets_in_path"] >= 2 and all(h["state"] in {"TX", "LA"} for h in run["hits"])
    katrina = events.run_scenario("hurdat:AL122005", recs)
    names = {h["city"]: h["zone"] for h in katrina["hits"]}
    assert names.get("New Orleans") == "hurricane force winds"
    assert "Columbus" not in names  # zones follow only the stretches of track at that strength


def test_polygon_footprints_from_geojson_kml_and_kmz(corpus):
    recs = _records(corpus)
    for data, name in ((KML, "cone.kml"), (_kmz(KML), "cone.kmz")):
        e = events.load_event(data, name, hazard="hurricane")
        run = events.run_event(e, recs)
        assert {h["city"] for h in run["hits"]} >= {"Houston"}
    fire = events.get_event("sample:north_bay_perimeter")
    assert [h["city"] for h in events.run_event(fire, recs)["hits"]] == ["Santa Rosa"]


def test_vague_assets_are_reported_as_possibly_in_path(corpus):
    recs = _records(corpus)
    boise = next(r for r in recs if r.location_precision == "metro")
    boise.status = "accepted"
    square = {"type": "Polygon", "coordinates": [[[-116.0, 43.3], [-115.8, 43.3], [-115.8, 43.5], [-116.0, 43.5],
                                                  [-116.0, 43.3]]]}
    run = events.run_event({"id": "t", "name": "t", "hazard": "wildfire", "polygon": square,
                            "zones": events.FIRE_ZONES}, recs)
    assert run["assets_in_path"] == 0 and run["possibly_in_path"] == 1


def test_live_nhc_cones_and_fire_perimeters(corpus, fake_session):
    current = {"activeStorms": [{"id": "al052026", "name": "Testa", "classification": "HU", "intensity": "100",
                                 "trackCone": {"advNum": "012", "issuance": "2026-09-01T15:00:00Z",
                                               "kmzFile": "https://www.nhc.noaa.gov/storm_graphics/api/AL052026_CONE_latest.kmz"}}]}
    s = fake_session({"CurrentStorms.json": FakeResponse(current), "CONE_latest.kmz": FakeResponse(content=_kmz(KML))})
    cones = events.fetch_nhc_cones(session=s)
    assert cones[0]["id"] == "nhc:al052026:012" and cones[0]["polygon"]["type"] == "Polygon"
    fires = {"type": "FeatureCollection", "features": [{"type": "Feature",
             "properties": {"poly_IncidentName": "Test Fire", "attr_IncidentSize": 5000},
             "geometry": {"type": "Polygon", "coordinates": [[[-122.8, 38.4], [-122.6, 38.4], [-122.6, 38.6],
                                                              [-122.8, 38.6], [-122.8, 38.4]]]}}]}
    s2 = fake_session({"WFIGS": FakeResponse(fires)})
    perims = events.fetch_fire_perimeters((30, -125, 45, -110), session=s2)
    assert perims[0]["hazard"] == "wildfire"
    assert [h["city"] for h in events.run_event(perims[0], _records(corpus))["hits"]] == ["Santa Rosa"]


def test_alert_text_and_webhook(corpus, fake_session):
    run = events.run_scenario("hurdat:AL182012", _records(corpus))
    alert = events.make_alert(run)
    assert "Sandy (2012)" in alert["text"] and alert["asset_ids"]
    s = fake_session({"hooks.slack.com": FakeResponse({"ok": True})})
    assert events.post_webhook("https://hooks.slack.com/services/x", alert, session=s) == 200
    assert s.calls[0][2] == {"text": alert["text"]}
    assert json.dumps(alert)  # serialisable for storage
