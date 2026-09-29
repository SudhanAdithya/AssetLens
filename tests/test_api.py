import os


def test_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ASSETLENS_DB", str(tmp_path / "t.db"))
    import importlib

    from assetlens import store
    importlib.reload(store)
    from assetlens import api
    importlib.reload(api)
    from fastapi.testclient import TestClient

    with TestClient(api.app) as client:
        s = client.get("/api/summary").json()
        assert s["assets"] == 36 and s["in_review"] == 1
        review = client.get("/api/assets", params={"status": "review"}).json()
        approved = client.post(f"/api/assets/{review[0]['asset_id']}/approve").json()
        assert approved["status"] == "accepted"
        run = client.post("/api/scenarios/florida_gulf_coast/run").json()
        assert run["assets_in_path"] > 0
