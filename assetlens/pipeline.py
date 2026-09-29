"""Run one document through parse, extract, resolve, verify, geocode and validate.

Each step appends to a trace so a reviewer can see what the agent did and why
a record was accepted or routed to review.
"""
from __future__ import annotations

import re
from pathlib import Path

from .citations import verify_citations
from .extract import run_extraction
from .geo import geocode
from .parse import parse_document
from .resolve import resolve_location
from .schema import AssetRecord, DocumentSummary
from .validate import validate_document, validate_record


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def process(path: str | Path, provider: str | None = None) -> tuple[DocumentSummary, list[AssetRecord], list[dict]]:
    trace: list[dict] = []

    def log(step, detail, asset=None):
        trace.append({"step": step, "asset": asset, "detail": detail})

    doc = parse_document(path)
    log("parse", f"{len(doc.pages)} pages, {sum(len(p.tables) for p in doc.pages)} tables detected")

    summary, records = run_extraction(doc, provider)
    log("extract", f"{len(records)} assets via {summary.extractor} ({summary.doc_type})")

    seen: dict[str, int] = {}
    for r in records:
        base = f"{doc.doc_id}:{slug(r.asset_name)}"
        seen[base] = seen.get(base, 0) + 1
        r.asset_id = base if seen[base] == 1 else f"{base}-{seen[base]}"

        if r.location_precision in {"metro", "state", "unknown"}:
            ok, why = resolve_location(r, doc)
            log("resolve", why, r.asset_name)

        failed = verify_citations(r, doc)
        if failed:
            log("verify", f"{failed} citation(s) not found on the cited page", r.asset_name)

        geocode(r)
        if "geocode_failed" in r.flags:
            log("geocode", "could not place this location", r.asset_name)
        elif "city_fuzzy_match" in r.flags:
            log("geocode", f"corrected city spelling to {r.city}", r.asset_name)

        validate_record(r)
        if r.status == "review":
            reasons = [f for f in r.flags if f in {"citation_unverified", "vague_location", "geocode_failed",
                                                   "ownership_out_of_range", "missing_value"}]
            log("route", f"sent to review: {', '.join(reasons)}", r.asset_name)

    doc_flags = validate_document(summary, records)
    if doc_flags:
        log("validate", f"document checks failed: {', '.join(doc_flags)}")
    accepted = sum(r.status == "accepted" for r in records)
    log("done", f"{accepted} accepted, {len(records) - accepted} in review")
    return summary, records, trace
