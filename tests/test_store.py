"""Register stores: SQLite always, Postgres with PostGIS when ASSETLENS_TEST_PG is set."""
from assetlens.events import get_event, run_event_on_store
from assetlens.pipeline import process
from assetlens.store import PostgresStore


def _load(store, corpus):
    for n in ("harborline", "cedar_ridge", "northgate"):
        store.save(*process(corpus / f"{n}_2026q2.pdf"))


def _exercise(store, corpus):
    _load(store, corpus)
    assert store.count_assets() == 36 and len(store.load_documents()) == 3
    review = store.load_assets(status="review")
    assert len(review) == 1
    rid = review[0].asset_id
    edited = store.review(rid, "edit", "ana", "address confirmed with the GP",
                          {"address": "742 Desert Willow Way", "city": "Boise", "state": "ID",
                           "location_precision": "street"})
    assert edited.status == "review" and edited.lat is not None and "vague_location" not in edited.flags
    assert store.review(rid, "approve", "ana").status == "accepted"
    assert [r["action"] for r in store.review_log(rid)] == ["approve", "edit"]
    other = store.load_assets(status="accepted")[0].asset_id
    assert store.review(other, "reject", "ana", "duplicate of another fund's asset").status == "rejected"
    assert store.history_for("Cedar Ridge Residential Fund III", "2026-09-30")
    assert store.history_for("Cedar Ridge Residential Fund III", "2026-06-30") == []
    aid = store.save_alert({"event_id": "x", "event_name": "Test", "text": "hi"})
    assert store.list_alerts()[0]["id"] == aid
    assert store.load_trace("cedar_ridge_2026q2")
    assert store.delete_document("northgate_2026q2") and store.count_assets() == 24


def test_sqlite_store(sqlite_store, corpus):
    _exercise(sqlite_store, corpus)


def test_postgis_store_matches_sqlite(pg_url, sqlite_store, corpus):
    pg = PostgresStore(pg_url)
    pg.con.execute("DELETE FROM assets; DELETE FROM documents; DELETE FROM traces; DELETE FROM reviews; "
                   "DELETE FROM alerts;")
    _load(pg, corpus)
    _load(sqlite_store, corpus)
    assert [r.model_dump() for r in pg.load_assets()] == [r.model_dump() for r in sqlite_store.load_assets()]
    for eid in ("hurdat:AL092008", "sample:gulf_cone", "sample:north_bay_perimeter"):
        e = get_event(eid)
        a, b = run_event_on_store(pg, e), run_event_on_store(sqlite_store, e)
        assert a["prefilter"] == "postgis" and b["prefilter"] == "python"
        assert [h["asset_id"] for h in a["hits"]] == [h["asset_id"] for h in b["hits"]]
    pg.con.execute("DELETE FROM assets; DELETE FROM documents; DELETE FROM traces; DELETE FROM reviews; "
                   "DELETE FROM alerts;")
    _exercise(pg, corpus)
