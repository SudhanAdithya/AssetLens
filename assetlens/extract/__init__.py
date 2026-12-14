"""Pick an extractor and fall back to the offline one if an LLM call fails."""
from __future__ import annotations

import logging
import os
import time

from ..schema import AssetRecord, DocumentSummary, ParsedDocument
from . import heuristic, llm

log = logging.getLogger(__name__)


def run_extraction(doc: ParsedDocument, provider: str | None = None,
                   use_images: bool = True) -> tuple[DocumentSummary, list[AssetRecord]]:
    provider = (provider or os.getenv("ASSETLENS_LLM", "heuristic")).lower()
    if provider == "heuristic":
        return heuristic.extract(doc)
    t0 = time.time()
    try:
        summary, records = llm.extract(doc, provider, use_images=use_images)
        if records:
            return summary, records
        log.warning("LLM returned no assets for %s, falling back", doc.doc_id)
        usage = summary.usage
    except Exception as exc:  # network, quota, bad JSON
        log.warning("LLM extraction failed for %s (%s), falling back", doc.doc_id, exc)
        usage = None
    summary, records = heuristic.extract(doc)
    summary.add_flag("llm_fallback")
    if usage is not None:
        summary.usage = usage
    summary.seconds = time.time() - t0
    return summary, records


__all__ = ["run_extraction", "heuristic", "llm"]
