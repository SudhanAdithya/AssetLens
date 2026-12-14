"""The HTTP API end to end, on a fresh register."""
import importlib

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, extended):
    monkeypatch.setenv("ASSETLENS_DB", str(tmp_path / "api.db"))
    monkeypatch.delenv("ASSETLENS_DATABASE_URL", raising=False)
    from assetlens import store

    store.reset_cache()
    from assetlens import api

    importlib.reload(api)
    monkeypatch.setattr(api, "UPLOADS", tmp_path / "uploads")
    from fastapi.testclient import TestClient

    with TestClient(api.app) as c:
        yield c
    store.reset_cache()


def test_register_review_and_exports(client):
    s = client.get("/api/summary").json()
    assert s["assets"] == 36 and s["in_review"] == 1
    assert client.get("/api/config").json()["hazard_model"] == "nri"
    review = client.get("/api/assets", params={"status": "review"}).json()
    rid = review[0]["asset_id"]
    assert client.get(f"/api/assets/{rid}").json()["document"]["doc_id"] == "cedar_ridge_2026q2"
    r = client.patch(f"/api/assets/{rid}", json={"changes": {"address": "1 Main Street", "city": "Boise",
                                                             "state": "ID", "location_precision": "street"}})
    assert r.status_code == 200
    assert client.post(f"/api/assets/{rid}/approve", json={"reviewer": "t"}).json()["status"] == "accepted"
    assert len(client.get("/api/review-log").json()) == 2
    assert client.get("/api/register.csv").text.count("\n") == 37
    assert "Portfolio exposure" in client.get("/api/exposure.md").text
    assert client.get("/api/hazards/counties", params={"hazard": "wildfire"}).json()["features"]


def test_citations_render_on_the_page(client):
    r = client.get("/api/documents/harborline_2026q2/pages/2.png",
                   params={"asset_id": "harborline_2026q2:keystone-distribution-park", "field": "value_usd",
                           "crop": True})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and len(r.content) > 1000
    t = client.get("/api/documents/cedar_ridge_2026q2/pages/2/text", params={"quote": "Canyon Commons"}).json()
    assert t["span"] and t["text"][t["span"][0]:t["span"][1]] == "Canyon Commons"


def test_upload_quarters_in_order(client, extended):
    for name in ("bluewater_2026q1.pdf", "bluewater_2026q2.pdf"):
        with open(extended / name, "rb") as f:
            res = client.post("/api/documents", files={"file": (name, f)})
        assert res.status_code == 200
    flags = {a["asset_name"]: a["flags"] for a in res.json()["assets"] if a["flags"]}
    assert any("value_jump" in f for f in flags.values())
    assert any("resolved_from_prior_report" in f for f in flags.values())
    current = [a for a in client.get("/api/assets").json() if a["current"]]
    assert len(current) == 36 + 22  # the Q1 schedule is history, not double counted
    assert client.post("/api/documents", files={"file": ("x.docx", b"x")}).status_code == 400


def test_scenarios_events_and_alerts(client):
    ids = [s["id"] for s in client.get("/api/scenarios").json()]
    assert "hurdat:AL122005" in ids and "sample:gulf_cone" in ids
    run = client.post("/api/scenarios/hurdat:AL122005/run", params={"alert": True}).json()
    assert run["assets_in_path"] > 0 and run["alert"]["id"]
    with open("assetlens/data/events/illustrative_fire_perimeter.geojson", "rb") as f:
        up = client.post("/api/events/upload", files={"file": ("fire.geojson", f)}).json()
    assert up["assets_in_path"] == 1
    assert len(client.get("/api/alerts").json()) == 2
    assert client.post("/api/scenarios/nope/run").status_code == 404
