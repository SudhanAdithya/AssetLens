"""A deterministic simulated LLM, for tests and the citation guard ablation.

It returns what the offline extractor finds, then corrupts a share of the
numeric fields the way a model hallucinates: a plausible but wrong number with
a confident quote that does not exist on the page. Nothing here is presented
as a real model result; the evaluation labels runs that use it as simulated.

ASSETLENS_MOCK_HALLUCINATION sets the share of records that get one corrupted
field (default 0.15).
"""
from __future__ import annotations

import os
import random
import zlib

from ..schema import AssetRecord, Citation, DocumentSummary, ParsedDocument, Usage
from . import heuristic


def _rng(doc_id: str) -> random.Random:
    return random.Random(zlib.crc32(doc_id.encode()))


def _fake_quote(field: str, value: float) -> str:
    if field == "value_usd":
        return f"${value:,.0f}"
    if field == "size_sqft":
        return f"{value:,.0f} sq ft"
    return f"{value:.0f}% interest"


def extract(doc: ParsedDocument) -> tuple[DocumentSummary, list[AssetRecord]]:
    summary, records = heuristic.extract(doc)
    summary.doc_type = "llm"
    summary.extractor = "llm:mock"
    rate = float(os.getenv("ASSETLENS_MOCK_HALLUCINATION", "0.15"))
    rng = _rng(doc.doc_id)
    chars = sum(len(p.text) for p in doc.pages)
    summary.usage = Usage(calls=1, input_tokens=chars // 4 + 1500 * len(doc.pages),
                          output_tokens=120 * len(records), images=len(doc.pages) if doc.file_type == "pdf" else 0)
    for r in records:
        r.extractor = "llm:mock"
        if rng.random() >= rate:
            continue
        options = [f for f in ("value_usd", "size_sqft", "ownership_pct") if getattr(r, f) is not None]
        if not options:
            continue
        fld = rng.choice(options)
        cit = r.citations.get(fld)
        if fld == "ownership_pct":
            new = float(rng.choice([55, 65, 75, 85, 95]))
            if new == r.ownership_pct:
                new = 45.0
        else:
            new = round(getattr(r, fld) * rng.uniform(1.15, 1.6), -3)
        setattr(r, fld, new)
        r.citations[fld] = Citation(page=cit.page if cit else 1, quote=_fake_quote(fld, new))
    return summary, records


def repair(doc: ParsedDocument, failures: list[tuple[AssetRecord, str]], usage: Usage) -> list[dict]:
    """Simulated re-quote: look the field up again on the cited page."""
    _, truth = heuristic.extract(doc)
    by_name = {r.asset_name.lower(): r for r in truth}
    usage.calls += 1
    usage.input_tokens += 400 * len(failures)
    usage.output_tokens += 60 * len(failures)
    fixes = []
    for rec, fld in failures:
        t = by_name.get(rec.asset_name.lower())
        cit = t.citations.get(fld) if t else None
        fixes.append({"asset_name": rec.asset_name, "field": fld,
                      "page": cit.page if cit else (rec.citations[fld].page if fld in rec.citations else 1),
                      "quote": cit.quote if cit else None,
                      "value": getattr(t, fld) if (t and cit) else None})
    return fixes
