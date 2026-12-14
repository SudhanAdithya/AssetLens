"""Table helpers shared by the parser and the extractors.

A fund's property schedule can be laid out in many ways. Columns are found by
matching header cells against synonyms, so a new manager's layout usually
works without code changes as long as its headers are recognisable.
"""
from __future__ import annotations

import re
from typing import Optional

HEADER_SYNONYMS = {
    "asset_name": ["property", "asset", "property name", "asset name", "description", "investment"],
    "asset_type": ["type", "sector", "property type", "use", "asset type", "property use"],
    "address": ["address", "street address", "street", "property address"],
    "city": ["city", "municipality"],
    "state": ["state", "st"],
    "zip": ["zip", "zip code", "postal code"],
    "location": ["location", "city, state", "market", "city / state", "city/state"],
    "size_sqft": ["size (sq ft)", "sq ft", "gla (sf)", "square feet", "size", "gla", "rsf", "rentable sf",
                  "net rentable area", "nra (sf)", "area (sf)"],
    "ownership_pct": ["ownership", "interest", "% owned", "ownership %", "share", "fund interest", "% interest"],
    "value_usd": ["fair value (usd)", "fair value", "value ($m)", "value", "appraised value", "gross value",
                  "fair value ($000s)", "gross value ($000s)", "carrying value", "market value", "nav"],
}


def norm_header(cell: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (cell or "").replace("\n", " ")).strip().lower()


def _fuzzy_field(h: str, taken: dict) -> Optional[str]:
    """Best synonym match for an OCR'd header cell, tolerant of a misread letter or two."""
    from difflib import SequenceMatcher

    best, best_score = None, 0.0
    first = h.split(" ")[0]
    for fld, names in HEADER_SYNONYMS.items():
        if fld in taken:
            continue
        for n in names:
            for cand in {h, first}:
                if len(cand) < 4 or len(n) < 4:
                    continue
                r = SequenceMatcher(None, cand, n).ratio()
                if r > best_score:
                    best, best_score = fld, r
    return best if best_score >= 0.74 else None


def map_header(header: list[Optional[str]], fuzzy: bool = False) -> dict[str, int]:
    """Map canonical field names to column indexes for one header row.

    Exact synonym matches win first; then the longest synonym that a cell
    starts with (so "Market Value" is a value column, not a "market" location
    column); `fuzzy` is for OCR output, where "City" can come back as "Cily".
    """
    cells = [norm_header(c) for c in header]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for idx, h in enumerate(cells):
        for fld, names in HEADER_SYNONYMS.items():
            if fld not in mapping and h in names:
                mapping[fld] = idx
                used.add(idx)
                break
    for idx, h in enumerate(cells):
        if not h or idx in used:
            continue
        best, best_len = None, 0
        for fld, names in HEADER_SYNONYMS.items():
            if fld in mapping:
                continue
            for n in names:
                if len(n) > 3 and h.startswith(n) and len(n) > best_len:
                    best, best_len = fld, len(n)
        if best is None and fuzzy:
            best = _fuzzy_field(h.strip("()[]|"), mapping)
        if best:
            mapping[best] = idx
            used.add(idx)
    return mapping


def is_header(row: list[Optional[str]], min_fields: int = 4, fuzzy: bool = False) -> bool:
    m = map_header(row, fuzzy=fuzzy)
    return "asset_name" in m and len(m) >= min_fields


def value_multiplier(header_cell: str) -> float:
    h = (header_cell or "").lower()
    if "($m)" in h or "million" in h or "($mm)" in h or "(usd m)" in h:
        return 1e6
    if "($000" in h or "thousand" in h or "($k)" in h or "(000s)" in h:
        return 1e3
    return 1.0


def stitch_tables(pages) -> list[str]:
    """Give continuation tables the header of the table they continue.

    A schedule that runs over a page break often repeats no header on the next
    page, so its rows would be dropped. When a page starts with a headerless
    table of the same width as the last schedule table on the previous page,
    the header is copied over. Citations still point at the page the row is
    actually printed on. Returns a list of notes for the agent trace.
    """
    notes = []
    last_header: Optional[list] = None
    for page in pages:
        new_tables = []
        for t_index, table in enumerate(page.tables):
            if not table:
                continue
            if is_header(table[0]):
                last_header = table[0]
                new_tables.append(table)
                continue
            if t_index == 0 and last_header is not None and len(table[0]) == len(last_header) and \
                    sum(1 for c in table[0] if (c or "").strip()) >= 3:
                new_tables.append([list(last_header)] + table)
                notes.append(f"page {page.number}: continued the schedule from the previous page "
                             f"({len(table)} rows without a header)")
                continue
            new_tables.append(table)
        page.tables = new_tables
        if not page.tables:
            last_header = None  # a page without any table ends the schedule
    return notes
