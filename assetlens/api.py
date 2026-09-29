"""HTTP API for the register, exposure, review queue and scenarios."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import store
from .risk import list_scenarios, model, portfolio_exposure, run_scenario, score_asset

ROOT = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT / "web" / "dist"


def _bootstrap() -> None:
    """On a fresh deploy, build the corpus and ingest it so the app is never empty."""
    con = store.connect()
    if con.execute("SELECT COUNT(*) FROM assets").fetchone()[0]:
        return
    from .cli import ingest
    from .synth.generate import generate

    corpus = ROOT / "corpus"
    if not any(corpus.glob("*.pdf")):
        generate(corpus)
    ingest([str(corpus)])


@asynccontextmanager
async def lifespan(_app):
    _bootstrap()
    yield


app = FastAPI(title="AssetLens", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def _asset_view(r) -> dict:
    d = r.model_dump()
    d["fund_share_usd"] = r.fund_share_usd
    d["risk"] = score_asset(r)
    return d


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/summary")
def summary():
    con = store.connect()
    assets = store.load_assets(con)
    docs = store.load_documents(con)
    return {
        "documents": len(docs),
        "assets": len(assets),
        "accepted": sum(a.status == "accepted" for a in assets),
        "in_review": sum(a.status == "review" for a in assets),
        "exposure": portfolio_exposure(assets),
        "model_note": model()["_note"],
    }


@app.get("/api/assets")
def assets(status: str | None = None):
    con = store.connect()
    return [_asset_view(a) for a in store.load_assets(con) if status in (None, a.status)]


@app.post("/api/assets/{asset_id}/approve")
def approve(asset_id: str):
    rec = store.approve(store.connect(), asset_id)
    if rec is None:
        raise HTTPException(404, "asset not found")
    return _asset_view(rec)


@app.get("/api/documents")
def documents():
    con = store.connect()
    return [{**d.model_dump(), "trace": store.load_trace(con, d.doc_id)} for d in store.load_documents(con)]


@app.get("/api/scenarios")
def scenarios():
    return list_scenarios()


@app.post("/api/scenarios/{scenario_id}/run")
def scenario(scenario_id: str):
    try:
        return run_scenario(scenario_id, store.load_assets(store.connect()))
    except KeyError:
        raise HTTPException(404, "scenario not found")


@app.get("/api/eval")
def eval_report():
    path = ROOT / "reports" / "eval.json"
    if not path.exists():
        raise HTTPException(404, "run `python -m assetlens.cli eval` first")
    return json.loads(path.read_text())


if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="static")

    @app.get("/{path:path}")
    def spa(path: str):
        return FileResponse(WEB_DIST / "index.html")
