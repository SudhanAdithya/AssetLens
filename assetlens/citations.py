"""Check that every cited quote really exists on the cited page.

This is the main guard against hallucinated values: a field whose quote cannot
be found on its page is treated as unverified and sends the record to review.
Matching ignores case and whitespace; longer quotes may also match fuzzily to
absorb small OCR or spacing differences, but short quotes (numbers, codes)
must match exactly, since a fuzzy "$48,400,000" would also accept "$48,900,000".
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .schema import AssetRecord, ParsedDocument

FUZZY_MIN_LEN = 12
FUZZY_THRESHOLD = 0.92


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def match_score(quote: str, page_text: str, fuzzy_threshold: float = FUZZY_THRESHOLD) -> float:
    """1.0 for an exact (normalised) match, the fuzzy ratio if it clears the threshold, else 0."""
    q, p = normalize(quote), normalize(page_text)
    if not q:
        return 0.0
    if q in p:
        return 1.0
    if len(q) < FUZZY_MIN_LEN or re.fullmatch(r"[\d$,.%\s()-]+", q):
        return 0.0
    window = len(q)
    step = max(1, window // 4)
    best = 0.0
    for start in range(0, max(1, len(p) - window + 1), step):
        r = SequenceMatcher(None, q, p[start:start + window]).ratio()
        if r > best:
            best = r
            if best >= 0.999:
                break
    return round(best, 3) if best >= fuzzy_threshold else 0.0


def quote_on_page(quote: str, page_text: str, fuzzy_threshold: float = FUZZY_THRESHOLD) -> bool:
    return match_score(quote, page_text, fuzzy_threshold) > 0


def verify_citations(record: AssetRecord, doc: ParsedDocument) -> list[str]:
    """Mark each citation verified or not; return the fields that failed."""
    pages = {p.number: p.text for p in doc.pages}
    failed = []
    for fld, cit in record.citations.items():
        cit.score = match_score(cit.quote, pages.get(cit.page, ""))
        cit.verified = cit.score > 0
        if not cit.verified:
            failed.append(fld)
    return failed
