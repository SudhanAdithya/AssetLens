"""HTTP API for the register, review queue, citations, exposure, events and evaluation."""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, events
from .config import DATA, ROOT, settings
from .risk import current_ids, model_note, portfolio_exposure, score_asset
from .store import get_store

log = logging.getLogger(__name__)
WEB_DIST = ROOT / "web" / "dist"
UPLOADS = ROOT / "var" / "uploads"
REPORTS = ROOT / "reports"
SUPPORTED = {".pdf", ".htm", ".html", ".txt"}


def store():
    return get_store()


def _bootstrap() -> None:
    """On a fresh deploy, build the corpus and ingest it so the app is never empty."""
    st = store()
    if st.count_assets() == 0:
        from .cli import ingest
        from .synth.generate import generate

        corpus = ROOT / "corpus"
        if not any(corpus.glob("*.pdf")):
            generate(corpus)
        ingest([str(corpus)], quiet=True)
    if not (REPORTS / "eval.json").exists():
        def _eval():
            try:
                from .cli import run_eval

                run_eval("core", str(ROOT / "corpus"), None, True, True, str(REPORTS))
            except Exception as exc:  # the dashboard works without it
                log.warning("bootstrap evaluation failed: %s", exc)
        threading.Thread(target=_eval, daemon=True).start()


def warm_up() -> None:
    """Load heavy modules and reference data once, before requests arrive.

    Sync endpoints run in a thread pool; if the first concurrent requests all
    trigger the lazy NumPy and Shapely imports at once, Python's import lock
    can deadlock. Loading everything here, on one thread, avoids that and makes
    the first page load fast.
    """
    import numpy  # noqa: F401
    import shapely  # noqa: F401

    from .geo import counties, gazetteer, states
    from .hazards import hurdat, nri

    gazetteer()
    states()
    counties()
    nri.table()
    nri.thresholds()
    hurdat._hurricane_segments()
    hurdat.us_landfalls()
    events.list_scenarios()


@asynccontextmanager
async def lifespan(_app):
    _bootstrap()
    warm_up()
    yield


app = FastAPI(title="AssetLens", version=__version__, lifespan=lifespan,
              description="Agentic document AI and geospatial risk for private real estate funds")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.add_middleware(GZipMiddleware, minimum_size=2000)


def _asset_view(r, with_risk: bool = True, current: Optional[bool] = None) -> dict:
    d = r.model_dump()
    d["fund_share_usd"] = r.fund_share_usd
    if current is not None:
        d["current"] = current
    if with_risk:
        d["risk"] = score_asset(r)
    return d


def _doc_or_404(doc_id: str):
    d = store().get_document(doc_id)
    if d is None:
        raise HTTPException(404, "document not found")
    return d


# ------------------------------------------------------------------ meta

@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__}


@app.get("/api/config")
def config():
    s = settings()
    st = store()
    return {"extractor": s.llm, "hazard_model": s.hazard_model, "online_geocode": s.online_geocode,
            "online_hazards": s.online_hazards, "store": type(st).__name__, "spatial_db": st.spatial,
            "orchestrator": s.orchestrator, "model_note": model_note(), "version": __version__}


@app.get("/api/summary")
def summary():
    st = store()
    assets = st.load_assets()
    cur = current_ids(assets)
    current = [a for a in assets if a.asset_id in cur]
    return {
        "documents": len(st.load_documents()),
        "assets": len(current),
        "accepted": sum(a.status == "accepted" for a in current),
        "in_review": sum(a.status == "review" for a in assets),
        "rejected": sum(a.status == "rejected" for a in current),
        "prior_quarter_records": len(assets) - len(current),
        "exposure": portfolio_exposure(assets),
        "model_note": model_note(),
    }


# ------------------------------------------------------------------ assets and review

class ReviewBody(BaseModel):
    reviewer: str = "reviewer"
    note: str = ""


class EditBody(ReviewBody):
    changes: dict[str, Any]


@app.get("/api/assets")
def assets(status: Optional[str] = None, doc_id: Optional[str] = None):
    """All records; `current` is false for records from a fund's earlier quarters."""
    st = store()
    cur = current_ids(st.load_assets())
    return [_asset_view(a, current=a.asset_id in cur) for a in st.load_assets(status=status, doc_id=doc_id)]


@app.get("/api/assets/{asset_id}")
def asset(asset_id: str):
    st = store()
    rec = st.get_asset(asset_id)
    if rec is None:
        raise HTTPException(404, "asset not found")
    doc = st.get_document(rec.doc_id)
    return {**_asset_view(rec), "document": doc.model_dump() if doc else None,
            "review_log": st.review_log(asset_id)}


def _review(asset_id: str, action: str, body: ReviewBody, changes: Optional[dict] = None):
    try:
        rec = store().review(asset_id, action, body.reviewer, body.note, changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if rec is None:
        raise HTTPException(404, "asset not found")
    return _asset_view(rec)


@app.post("/api/assets/{asset_id}/approve")
def approve(asset_id: str, body: Optional[ReviewBody] = None):
    return _review(asset_id, "approve", body or ReviewBody())


@app.post("/api/assets/{asset_id}/reject")
def reject(asset_id: str, body: Optional[ReviewBody] = None):
    return _review(asset_id, "reject", body or ReviewBody())


@app.patch("/api/assets/{asset_id}")
def edit(asset_id: str, body: EditBody):
    return _review(asset_id, "edit", body, body.changes)


@app.get("/api/review-log")
def review_log(asset_id: Optional[str] = None):
    return store().review_log(asset_id)


# ------------------------------------------------------------------ documents

@app.get("/api/documents")
def documents():
    st = store()
    return [{**d.model_dump(), "trace": st.load_trace(d.doc_id)} for d in st.load_documents()]


@app.get("/api/documents/{doc_id}")
def document(doc_id: str):
    st = store()
    d = _doc_or_404(doc_id)
    return {**d.model_dump(), "trace": st.load_trace(doc_id),
            "assets": [_asset_view(a, with_risk=False) for a in st.load_assets(doc_id=doc_id)]}


def _run_and_save(path: Path, provider: Optional[str]) -> dict:
    from .agent import AgentConfig
    from .pipeline import process

    st = store()
    cfg = AgentConfig.from_settings(settings(), provider)
    summary_, records, trace = process(path, config=cfg, history=st.history_for)
    st.save(summary_, records, trace)
    return {**summary_.model_dump(), "trace": trace, "assets": [_asset_view(r) for r in records]}


@app.post("/api/documents")
async def upload(file: UploadFile = File(...), llm: Optional[str] = Form(None)):
    name = Path(file.filename or "upload").name
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(400, f"unsupported file type {suffix}; use PDF, HTML or TXT")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(name).stem)[:80] or "upload"
    UPLOADS.mkdir(parents=True, exist_ok=True)
    dest = UPLOADS / f"{stem}{suffix}"
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        return _run_and_save(dest, llm)
    except Exception as exc:
        log.exception("processing %s failed", dest)
        raise HTTPException(422, f"could not process {name}: {exc}")


@app.post("/api/documents/{doc_id}/reprocess")
def reprocess(doc_id: str, llm: Optional[str] = None):
    d = _doc_or_404(doc_id)
    path = Path(d.source_path)
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        raise HTTPException(410, "the source file is no longer available")
    return _run_and_save(path, llm)


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str):
    if not store().delete_document(doc_id):
        raise HTTPException(404, "document not found")
    return {"deleted": doc_id}


def _source(doc_id: str) -> Path:
    d = _doc_or_404(doc_id)
    p = Path(d.source_path)
    p = p if p.is_absolute() else ROOT / p
    if not p.exists():
        raise HTTPException(410, "the source file is no longer available")
    return p


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: str):
    p = _source(doc_id)
    return FileResponse(p, filename=p.name)


def _quote_for(asset_id: Optional[str], field: Optional[str], quote: Optional[str]) -> Optional[str]:
    if quote:
        return quote
    if asset_id and field:
        rec = store().get_asset(asset_id)
        if rec and field in rec.citations:
            return rec.citations[field].quote
    return None


@app.get("/api/documents/{doc_id}/pages/{page}.png")
def page_image(doc_id: str, page: int, quote: Optional[str] = None, asset_id: Optional[str] = None,
               field: Optional[str] = None, crop: bool = False):
    from .render import PageRenderer

    d = _doc_or_404(doc_id)
    p = _source(doc_id)
    if p.suffix.lower() != ".pdf":
        raise HTTPException(400, "page images exist for PDF documents only; use the text endpoint")
    if page < 1 or page > max(1, d.pages):
        raise HTTPException(404, "page out of range")
    scanned = d.page_labels is not None and d.scanned_pages > 0
    png = PageRenderer(settings().page_cache).png(str(p), doc_id, page, _quote_for(asset_id, field, quote),
                                                  scanned=scanned, crop=crop)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/documents/{doc_id}/pages/{page}/text")
def page_text(doc_id: str, page: int, quote: Optional[str] = None, asset_id: Optional[str] = None,
              field: Optional[str] = None):
    from .parse import parse_document
    from .render import quote_span

    doc = parse_document(_source(doc_id))
    pg = doc.page(page)
    if pg is None:
        raise HTTPException(404, "page out of range")
    q = _quote_for(asset_id, field, quote)
    span = quote_span(pg.text, q) if q else None
    return {"page": page, "label": pg.label, "source": pg.source, "text": pg.text, "quote": q,
            "span": list(span) if span else None}


# ------------------------------------------------------------------ exposure and exports

@app.get("/api/exposure")
def exposure():
    return {**portfolio_exposure(store().load_assets()), "model_note": model_note()}


@app.get("/api/exposure.md", response_class=PlainTextResponse)
def exposure_md():
    from .cli import exposure_markdown

    return exposure_markdown(portfolio_exposure(store().load_assets()), model_note())


@app.get("/api/register.csv")
def register_csv():
    from .cli import asset_rows, to_csv

    return Response(to_csv(asset_rows(store().load_assets())), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=assetlens_register.csv"})


@lru_cache(maxsize=4)
def _county_layer(hazard: str) -> dict:
    from .hazards import nri

    gj = json.loads((DATA / "us_counties.geojson").read_text())
    from .geo import COUNTY_CROSSWALK

    feats = []
    for f in gj["features"]:
        fips = COUNTY_CROSSWALK.get(f["id"], f["id"])
        c = nri.county_bands(fips)
        if c is None:
            continue
        band = c["bands"][hazard]
        if band == "low":
            continue  # keep the layer light: low counties are the map background
        feats.append({"type": "Feature", "geometry": f["geometry"],
                      "properties": {"fips": fips, "name": f["properties"]["name"], "state": f["properties"]["state"],
                                     "band": band, "percentile": c["percentile"][hazard],
                                     "rating": c["ratings"]["inland_flood" if hazard == "flood" else hazard]}})
    return {"type": "FeatureCollection", "features": feats}


@app.get("/api/basemap/states")
def basemap_states():
    """US state outlines, so the map stays readable when tile servers are unreachable."""
    return Response((DATA / "us_states.geojson").read_bytes(), media_type="application/geo+json",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/hazards/counties")
def hazard_counties(hazard: str = Query("hurricane", pattern="^(hurricane|flood|wildfire)$")):
    return _county_layer(hazard)


# ------------------------------------------------------------------ scenarios, events and alerts

@app.get("/api/scenarios")
def scenarios():
    return events.list_scenarios()


@app.get("/api/scenarios/{scenario_id}")
def scenario_detail(scenario_id: str):
    e = events.get_event(scenario_id)
    if e is None:
        raise HTTPException(404, "scenario not found")
    return e


@app.post("/api/scenarios/{scenario_id}/run")
def scenario(scenario_id: str, alert: bool = False):
    e = events.get_event(scenario_id)
    if e is None:
        raise HTTPException(404, "scenario not found")
    st = store()
    res = events.run_event_on_store(st, e)
    if alert:
        res["alert"] = events.make_alert(res)
        res["alert"]["id"] = st.save_alert(res["alert"])
    return res


def _run_events(evs: list[dict], webhook: Optional[str]) -> list[dict]:
    st = store()
    out = []
    hook = webhook or settings().alert_webhook
    for e in evs:
        res = events.run_event_on_store(st, e)
        a = events.make_alert(res)
        a["id"] = st.save_alert(a)
        if hook and res["assets_in_path"]:
            try:
                a["webhook_status"] = events.post_webhook(hook, a)
            except Exception as exc:
                a["webhook_status"] = f"failed: {exc}"
        res["alert"] = a
        out.append(res)
    return out


@app.post("/api/events/upload")
async def event_upload(file: UploadFile = File(...), hazard: Optional[str] = Form(None),
                       name: Optional[str] = Form(None), webhook: Optional[str] = Form(None)):
    data = await file.read()
    try:
        e = events.load_event(data, file.filename or "footprint.geojson", name=name, hazard=hazard)
    except Exception as exc:
        raise HTTPException(400, f"could not read the footprint: {exc}")
    return _run_events([e], webhook)[0]


@app.post("/api/events/live/{feed}")
def event_live(feed: str, webhook: Optional[str] = None):
    try:
        if feed == "nhc":
            evs = events.fetch_nhc_cones()
        elif feed == "fires":
            recs = [r for r in store().load_assets(status="accepted") if r.lat is not None]
            bbox = (min(r.lat for r in recs) - 1, min(r.lon for r in recs) - 1,
                    max(r.lat for r in recs) + 1, max(r.lon for r in recs) + 1) if recs else None
            evs = events.fetch_fire_perimeters(bbox)
        else:
            raise HTTPException(404, "feed must be nhc or fires")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"could not reach the {feed} feed: {exc}")
    return {"feed": feed, "events": len(evs), "results": _run_events(evs, webhook)}


@app.get("/api/alerts")
def alerts():
    return store().list_alerts()


# ------------------------------------------------------------------ evaluation

@app.get("/api/eval")
def eval_report(suite: str = "core"):
    path = REPORTS / ("eval.json" if suite == "core" else f"eval_{suite}.json")
    if not path.exists():
        raise HTTPException(404, f"run `assetlens eval --suite {suite}` first")
    return json.loads(path.read_text())


# ------------------------------------------------------------------ web app

if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="static")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "not found")
        target = WEB_DIST / path
        if path and target.is_file():
            return FileResponse(target)
        return FileResponse(WEB_DIST / "index.html")
