"""Check that every cited quote really exists on the cited page.

This is the main guard against hallucinated values: a field whose quote cannot
be found on its page is treated as unverified and sends the record to review.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .schema import AssetRecord, ParsedDocument


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def quote_on_page(quote: str, page_text: str, fuzzy_threshold: float = 0.92) -> bool:
    q, p = normalize(quote), normalize(page_text)
    if not q:
        return False
    if q in p:
        return True
    # Fuzzy fallback for small OCR or spacing differences in longer quotes
    if len(q) < 12:
        return False
    window = len(q)
    step = max(1, window // 4)
    for start in range(0, max(1, len(p) - window + 1), step):
        if SequenceMatcher(None, q, p[start:start + window]).ratio() >= fuzzy_threshold:
            return True
    return False


def verify_citations(record: AssetRecord, doc: ParsedDocument) -> int:
    """Mark each citation verified or not; return the number that failed."""
    pages = {p.number: p.text for p in doc.pages}
    failed = 0
    for cit in record.citations.values():
        cit.verified = quote_on_page(cit.quote, pages.get(cit.page, ""))
        if not cit.verified:
            failed += 1
    return failed
