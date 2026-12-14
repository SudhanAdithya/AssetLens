"""The document agent, as a graph of steps with conditional routing.

    parse -> classify -> extract -> [resolve] -> verify --(failed quotes, LLM, budget left)--> repair
                                                    ^                                          |
                                                    +------------------------------------------+
                                                 verify -> geocode -> validate -> finish

* resolve searches other pages and the fund's prior reports for vague locations
* verify checks every quote against the text of its cited page
* repair asks the LLM to re-quote failed fields, then verification runs again
* validate applies record, document and quarter on quarter checks and routes
  each record to the register or the human review queue

The graph is declared once. It runs on a small built-in executor by default,
or on LangGraph (ASSETLENS_ORCHESTRATOR=langgraph) when it is installed; both
produce the same result. Each step appends to a trace so a reviewer can see
what the agent did and why.

AgentConfig switches steps off for the evaluation ablations, and
AgentConfig.baseline() is the single extraction call with no checks.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import geo
from .citations import verify_citations
from .extract import llm, run_extraction
from .extract.heuristic import parse_number
from .states import normalize_state
from .parse import parse_with_notes
from .resolve import VAGUE, resolve_location
from .schema import AssetRecord, Citation, DocumentSummary
from .validate import REVIEW_FLAGS, check_duplicates, check_history, validate_document, validate_record

START, END = "__start__", "__end__"


@dataclass
class AgentConfig:
    provider: Optional[str] = None
    citation_check: bool = True
    resolve: bool = True
    repair: bool = True
    validate: bool = True
    use_images: bool = True
    online_geocode: Optional[bool] = None
    max_repair_rounds: int = 1
    orchestrator: str = "builtin"
    ocr_lang: str = "eng"

    @classmethod
    def from_settings(cls, s, provider: Optional[str] = None) -> "AgentConfig":
        return cls(provider=provider or s.llm, use_images=s.use_images, online_geocode=s.online_geocode,
                   max_repair_rounds=s.max_repair_rounds, orchestrator=s.orchestrator, ocr_lang=s.ocr_lang)

    @classmethod
    def baseline(cls, provider: Optional[str] = None) -> "AgentConfig":
        """One extraction call and nothing else: no search, no quote check, no repair, no validation."""
        return cls(provider=provider, citation_check=False, resolve=False, repair=False, validate=False)

    def but(self, **changes) -> "AgentConfig":
        return replace(self, **changes)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _log(state: dict, step: str, detail: str, asset: Optional[str] = None, **extra) -> None:
    entry = {"step": step, "asset": asset, "detail": detail}
    entry.update(extra)
    state["trace"].append(entry)


# ------------------------------------------------------------------ nodes

_PARSE_CACHE: dict[tuple, tuple] = {}


def _parse_cached(path: str, ocr_lang: str):
    """Parsing (OCR in particular) is deterministic, so evaluation runs reuse it."""
    p = Path(path)
    key = (str(p.resolve()), p.stat().st_mtime_ns, ocr_lang)
    if key not in _PARSE_CACHE:
        if len(_PARSE_CACHE) > 64:
            _PARSE_CACHE.clear()
        _PARSE_CACHE[key] = parse_with_notes(path, ocr_lang)
    doc, notes = _PARSE_CACHE[key]
    return doc.model_copy(deep=True), list(notes)


def node_parse(state: dict) -> dict:
    t0 = time.time()
    cfg: AgentConfig = state["config"]
    doc, notes = _parse_cached(state["path"], cfg.ocr_lang)
    scanned = sum(1 for p in doc.pages if p.source.startswith("ocr"))
    tables = sum(len(p.tables) for p in doc.pages)
    _log(state, "parse", f"{len(doc.pages)} pages ({scanned} scanned), {tables} tables detected",
         ms=round((time.time() - t0) * 1000))
    for n in notes:
        _log(state, "parse", n)
    return {"doc": doc}


def node_classify(state: dict) -> dict:
    doc = state["doc"]
    counts: dict[str, list[int]] = {}
    for p in doc.pages:
        counts.setdefault(p.label, []).append(p.number)
    detail = "; ".join(f"{label} on p. {', '.join(map(str, nums))}" for label, nums in counts.items())
    _log(state, "classify", detail)
    return {}


def node_extract(state: dict) -> dict:
    t0 = time.time()
    cfg: AgentConfig = state["config"]
    doc = state["doc"]
    summary, records = run_extraction(doc, cfg.provider, use_images=cfg.use_images)
    summary.pages = len(doc.pages)
    summary.scanned_pages = sum(1 for p in doc.pages if p.source.startswith("ocr"))
    summary.page_labels = {p.number: p.label for p in doc.pages}
    seen: dict[str, int] = {}
    for r in records:
        base = f"{doc.doc_id}:{slug(r.asset_name)}"
        seen[base] = seen.get(base, 0) + 1
        r.asset_id = base if seen[base] == 1 else f"{base}-{seen[base]}"
        r.fund_name = r.fund_name or summary.fund_name
        r.report_date = r.report_date or summary.report_date
    u = summary.usage
    cost = f", {u.input_tokens + u.output_tokens:,} tokens" if u.calls else ""
    _log(state, "extract", f"{len(records)} assets via {summary.extractor} ({summary.doc_type}){cost}",
         ms=round((time.time() - t0) * 1000))
    if "llm_fallback" in summary.flags:
        _log(state, "extract", "LLM call failed or returned nothing; used the offline extractor")
    return {"summary": summary, "records": records}


def _history(state: dict) -> list[AssetRecord]:
    """History may be a list, or a callable (fund_name, report_date) -> records resolved once the
    fund and report date are known (the register store passes one)."""
    h = state.get("history")
    if callable(h):
        s: DocumentSummary = state["summary"]
        h = list(h(s.fund_name, s.report_date) or [])
        state["history"] = h
    return h or []


def node_resolve(state: dict) -> dict:
    history = _history(state)
    for r in state["records"]:
        if r.location_precision in VAGUE:
            ok, why = resolve_location(r, state["doc"], history)
            _log(state, "resolve", why, r.asset_name)
    return {}


def node_verify(state: dict) -> dict:
    doc = state["doc"]
    failures: list[tuple[str, str]] = []
    for r in state["records"]:
        failed = verify_citations(r, doc)
        for f in failed:
            failures.append((r.asset_id, f))
        if failed:
            _log(state, "verify", f"quote not found on the cited page for: {', '.join(failed)}", r.asset_name)
    total = sum(len(r.citations) for r in state["records"])
    _log(state, "verify", f"{total - len(failures)} of {total} quotes found on their cited pages")
    return {"failures": failures}


def route_after_extract(state: dict) -> str:
    return "resolve" if state["config"].resolve else "verify"


def route_after_verify(state: dict) -> str:
    cfg: AgentConfig = state["config"]
    summary: DocumentSummary = state["summary"]
    can_repair = (cfg.citation_check and cfg.repair and summary.extractor.startswith("llm:")
                  and "llm_fallback" not in summary.flags)
    if state.get("failures") and can_repair and state.get("repair_round", 0) < cfg.max_repair_rounds:
        return "repair"
    return "geocode"


NUMERIC = {"value_usd", "size_sqft", "ownership_pct"}


def _coerce(fld: str, value: Any, quote: str) -> Any:
    if fld in NUMERIC:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        v = parse_number(str(value)) if value is not None else parse_number(quote)
        if v is not None and fld == "value_usd" and re.search(r"million", quote, re.I):
            v *= 1e6
        return v
    if fld == "state":
        return normalize_state(str(value)) if value else None
    return str(value).strip() if value is not None else None


def node_repair(state: dict) -> dict:
    cfg: AgentConfig = state["config"]
    by_id = {r.asset_id: r for r in state["records"]}
    pairs = [(by_id[a], f) for a, f in state["failures"] if a in by_id]
    rnd = state.get("repair_round", 0) + 1
    try:
        fixes = llm.repair(state["doc"], pairs, cfg.provider or "", state["summary"].usage)
    except Exception as exc:
        _log(state, "repair", f"repair call failed ({exc}); leaving fields unverified")
        return {"repair_round": rnd, "failures": state["failures"]}
    fixed = removed = 0
    by_name = {}
    for r in state["records"]:
        by_name.setdefault(r.asset_name.lower(), r)
    for fx in fixes:
        rec = by_name.get(str(fx.get("asset_name", "")).lower())
        fld = fx.get("field")
        if rec is None or not fld:
            continue
        if fx.get("quote"):
            rec.citations[fld] = Citation(page=int(fx.get("page") or 1), quote=str(fx["quote"]))
            if fld != "asset_name":
                setattr(rec, fld, _coerce(fld, fx.get("value"), str(fx["quote"])))
            rec.add_flag("repaired_citation")
            fixed += 1
        elif fld != "asset_name":
            setattr(rec, fld, None)
            rec.citations.pop(fld, None)
            rec.add_flag("unsupported_field_removed")
            removed += 1
    _log(state, "repair", f"round {rnd}: re-quoted {fixed} field(s), removed {removed} unsupported field(s)")
    return {"repair_round": rnd}


def node_geocode(state: dict) -> dict:
    cfg: AgentConfig = state["config"]
    for r in state["records"]:
        geo.geocode(r, online=cfg.online_geocode)
        if "geocode_failed" in r.flags:
            _log(state, "geocode", "could not place this location", r.asset_name)
        elif "city_fuzzy_match" in r.flags:
            _log(state, "geocode", f"corrected city spelling to {r.city}", r.asset_name)
        elif r.geocode_method in {"metro_centroid", "state_centroid"}:
            _log(state, "geocode", f"placed at {r.geocode_method.replace('_', ' ')}, "
                                   f"uncertainty radius {r.location_radius_km:.0f} km", r.asset_name)
    placed = sum(1 for r in state["records"] if r.lat is not None)
    _log(state, "geocode", f"{placed} of {len(state['records'])} assets placed")
    return {}


def node_validate(state: dict) -> dict:
    cfg: AgentConfig = state["config"]
    summary: DocumentSummary = state["summary"]
    records: list[AssetRecord] = state["records"]
    if not cfg.validate:
        for r in records:
            r.status = "accepted"
        _log(state, "validate", "checks disabled (baseline run): every record accepted")
        return {}
    check_duplicates(records)
    for note in check_history(records, _history(state), summary):
        _log(state, "history", note)
    for r in records:
        validate_record(r, citation_check=cfg.citation_check)
        if r.status == "review":
            reasons = [f for f in r.flags if f in REVIEW_FLAGS]
            _log(state, "route", f"sent to review: {', '.join(reasons)}", r.asset_name)
    doc_flags = validate_document(summary, records)
    if doc_flags:
        _log(state, "validate", f"document checks failed: {', '.join(doc_flags)}")
    return {}


def node_finish(state: dict) -> dict:
    summary: DocumentSummary = state["summary"]
    records = state["records"]
    summary.seconds = round(time.time() - state["t0"], 3)
    accepted = sum(r.status == "accepted" for r in records)
    _log(state, "done", f"{accepted} accepted, {len(records) - accepted} in review", ms=round(summary.seconds * 1000))
    return {}


# ------------------------------------------------------------------ graph

NODES: dict[str, Callable[[dict], dict]] = {
    "parse": node_parse, "classify": node_classify, "extract": node_extract, "resolve": node_resolve,
    "verify": node_verify, "repair": node_repair, "geocode": node_geocode, "validate": node_validate,
    "finish": node_finish,
}
EDGES = [(START, "parse"), ("parse", "classify"), ("classify", "extract"), ("resolve", "verify"),
         ("repair", "verify"), ("geocode", "validate"), ("validate", "finish"), ("finish", END)]
CONDITIONAL = {"extract": (route_after_extract, {"resolve": "resolve", "verify": "verify"}),
               "verify": (route_after_verify, {"repair": "repair", "geocode": "geocode"})}


class Graph:
    """Minimal executor with the same semantics as a compiled LangGraph StateGraph."""

    def __init__(self, nodes, edges, conditional):
        self.nodes, self.conditional = nodes, conditional
        self.next = {a: b for a, b in edges}

    def invoke(self, state: dict, max_steps: int = 50) -> dict:
        node = self.next[START]
        for _ in range(max_steps):
            if node == END:
                return state
            state.update(self.nodes[node](state) or {})
            if node in self.conditional:
                fn, mapping = self.conditional[node]
                node = mapping[fn(state)]
            else:
                node = self.next[node]
        raise RuntimeError("agent exceeded its step budget")


def build_langgraph():
    from typing import TypedDict

    from langgraph.graph import END as LG_END
    from langgraph.graph import START as LG_START
    from langgraph.graph import StateGraph

    class AgentState(TypedDict, total=False):
        path: str
        config: Any
        history: Any
        doc: Any
        summary: Any
        records: Any
        trace: Any
        failures: Any
        repair_round: int
        t0: float

    g = StateGraph(AgentState)
    for name, fn in NODES.items():
        g.add_node(name, fn)
    for a, b in EDGES:
        g.add_edge(LG_START if a == START else a, LG_END if b == END else b)
    for name, (fn, mapping) in CONDITIONAL.items():
        g.add_conditional_edges(name, fn, mapping)
    return g.compile()


_GRAPHS: dict[str, Any] = {}


def graph(orchestrator: str = "builtin"):
    if orchestrator not in _GRAPHS:
        _GRAPHS[orchestrator] = build_langgraph() if orchestrator == "langgraph" else Graph(NODES, EDGES, CONDITIONAL)
    return _GRAPHS[orchestrator]


def run(path: str | Path, config: Optional[AgentConfig] = None,
        history: Iterable[AssetRecord] | Callable = ()) -> tuple[DocumentSummary, list[AssetRecord], list[dict]]:
    cfg = config or AgentConfig()
    state = {"path": str(path), "config": cfg, "history": history if callable(history) else list(history),
             "trace": [], "repair_round": 0, "failures": [], "t0": time.time()}
    final = graph(cfg.orchestrator).invoke(state)
    return final["summary"], final["records"], final["trace"]
