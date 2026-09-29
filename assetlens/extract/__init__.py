"""Pick an extractor from ASSETLENS_LLM and fall back to the offline one on failure."""
from __future__ import annotations

import logging
import os

from ..schema import AssetRecord, DocumentSummary, ParsedDocument
from . import heuristic, llm

log = logging.getLogger(__name__)


def run_extraction(doc: ParsedDocument, provider: str | None = None) -> tuple[DocumentSummary, list[AssetRecord]]:
    provider = (provider or os.getenv("ASSETLENS_LLM", "heuristic")).lower()
    if provider == "heuristic":
        return heuristic.extract(doc)
    try:
        summary, records = llm.extract(doc, provider)
        if records:
            return summary, records
        log.warning("LLM returned no assets for %s, falling back", doc.doc_id)
    except Exception as exc:  # network, quota, bad JSON
        log.warning("LLM extraction failed for %s (%s), falling back", doc.doc_id, exc)
    summary, records = heuristic.extract(doc)
    summary.flags.append("llm_fallback")
    return summary, records
