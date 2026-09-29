"""Offline extractor that needs no API key.

It handles three document shapes: schedule tables with varied headers,
narrative property write ups, and SEC Schedule III property listings. It is the
default for tests and the fallback when an LLM call fails.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from ..geo import known_cities_for_state
from ..schema import AssetRecord, Citation, DocumentSummary, ParsedDocument

HEADER_SYNONYMS = {
    "asset_name": ["property", "asset", "property name", "description"],
    "asset_type": ["type", "sector", "property type", "use"],
    "address": ["address", "street address", "street"],
    "city": ["city"],
    "state": ["state", "st"],
    "location": ["location", "city, state", "market"],
    "size_sqft": ["size (sq ft)", "sq ft", "gla (sf)", "square feet", "size", "gla", "rsf"],
    "ownership_pct": ["ownership", "interest", "% owned", "ownership %", "share"],
    "value_usd": ["fair value (usd)", "fair value", "value ($m)", "value", "appraised value", "gross value"],
}
TYPE_WORDS = {
    "industrial": "industrial", "logistics": "industrial", "warehouse": "industrial",
    "office": "office", "multifamily": "multifamily", "residential": "multifamily", "apartment": "multifamily",
    "retail": "retail", "shopping": "retail", "hotel": "hotel", "hospitality": "hotel",
}
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def parse_number(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    m = re.search(r"-?[\d,]*\.?\d+", text.replace("$", ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def normalize_type(text: Optional[str]) -> str:
    t = (text or "").lower()
    for word, canon in TYPE_WORDS.items():
        if word in t:
            return canon
    return "other"


def _join(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- summary

def extract_summary(doc: ParsedDocument) -> DocumentSummary:
    first = doc.pages[0].text if doc.pages else ""
    full = _join(doc.full_text())
    summary = DocumentSummary(doc_id=doc.doc_id, source_path=doc.source_path)
    lines = [ln.strip() for ln in first.splitlines() if ln.strip()]
    if lines:
        summary.fund_name = lines[0][:120]
    m = re.search(rf"period ended ({MONTHS}) (\d{{1,2}}), (\d{{4}})", full)
    if m:
        summary.report_date = datetime.strptime(" ".join(m.groups()), "%B %d %Y").date().isoformat()
    m = re.search(r"Number of properties:?\s*(\d+)", full, re.I)
    if m:
        summary.stated_asset_count = int(m.group(1))
    m = re.search(r"Total real estate value:?\s*\$\s?([\d,\.]+)\s*(million|billion)?", full, re.I)
    if m:
        val = float(m.group(1).replace(",", ""))
        mult = {"million": 1e6, "billion": 1e9}.get((m.group(2) or "").lower(), 1)
        summary.stated_total_value_usd = val * mult
    return summary


# ---------------------------------------------------------------- tables

def _map_header(header: list[Optional[str]]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(header):
        h = (cell or "").strip().lower()
        for field, names in HEADER_SYNONYMS.items():
            if field in mapping:
                continue
            if h in names or any(h.startswith(n) for n in names if len(n) > 3):
                mapping[field] = idx
                break
    return mapping


def _value_multiplier(header_cell: str) -> float:
    h = header_cell.lower()
    if "($m)" in h or "million" in h or "($mm)" in h:
        return 1e6
    if "($000" in h or "thousand" in h:
        return 1e3
    return 1.0


def extract_from_tables(doc: ParsedDocument) -> list[AssetRecord]:
    records: list[AssetRecord] = []
    for page in doc.pages:
        for table in page.tables:
            if len(table) < 2:
                continue
            mapping = _map_header(table[0])
            if "asset_name" not in mapping or len(mapping) < 4:
                continue
            mult = _value_multiplier(table[0][mapping["value_usd"]] or "") if "value_usd" in mapping else 1.0
            for row in table[1:]:
                cell = lambda f: (row[mapping[f]] or "").strip() if f in mapping and mapping[f] < len(row) else None
                name = cell("asset_name")
                if not name or name.lower().startswith("total"):
                    continue
                rec = AssetRecord(doc_id=doc.doc_id, asset_name=_join(name))
                cits: dict[str, Citation] = {"asset_name": Citation(page=page.number, quote=_join(name))}
                if cell("asset_type"):
                    rec.asset_type = normalize_type(cell("asset_type"))
                    cits["asset_type"] = Citation(page=page.number, quote=_join(cell("asset_type")))
                if cell("address"):
                    rec.address = _join(cell("address"))
                    cits["address"] = Citation(page=page.number, quote=rec.address)
                if cell("city"):
                    rec.city = _join(cell("city"))
                    cits["city"] = Citation(page=page.number, quote=rec.city)
                if cell("state"):
                    rec.state = cell("state").upper()[:2]
                if cell("location") and not rec.city:
                    loc = _join(cell("location"))
                    m = re.match(r"(.+?),\s*([A-Z]{2})$", loc)
                    if m:
                        rec.city, rec.state = m.group(1), m.group(2)
                    else:
                        rec.city = loc
                    cits["city"] = Citation(page=page.number, quote=loc)
                if cell("size_sqft"):
                    rec.size_sqft = parse_number(cell("size_sqft"))
                    cits["size_sqft"] = Citation(page=page.number, quote=cell("size_sqft"))
                if cell("ownership_pct"):
                    rec.ownership_pct = parse_number(cell("ownership_pct"))
                    cits["ownership_pct"] = Citation(page=page.number, quote=cell("ownership_pct"))
                if cell("value_usd"):
                    v = parse_number(cell("value_usd"))
                    rec.value_usd = v * mult if v is not None else None
                    cits["value_usd"] = Citation(page=page.number, quote=cell("value_usd"))
                rec.location_precision = "street" if rec.address and rec.city else ("city" if rec.city else "unknown")
                rec.citations = cits
                records.append(rec)
    return records


# ---------------------------------------------------------------- narrative

NARRATIVE = re.compile(
    r"(?P<name>[A-Z][A-Za-z0-9' ]+?)\. (?P=name) is a (?P<sqft>[\d,]+) square foot (?P<type>[a-z]+) property "
    r"(?:located at (?P<addr>[^,]+), (?P<city>[^,]+), (?P<state>[A-Z]{2})|located in the (?P<metro>[A-Za-z .]+?) metro area)\. "
    r"The fund holds a (?P<pct>[\d.]+)% interest\. Appraised value at quarter end was \$(?P<val>[\d,.]+) million\."
)


def extract_from_narrative(doc: ParsedDocument) -> list[AssetRecord]:
    records = []
    for page in doc.pages:
        text = _join(page.text)
        for m in NARRATIVE.finditer(text):
            rec = AssetRecord(doc_id=doc.doc_id, asset_name=m.group("name"))
            rec.asset_type = normalize_type(m.group("type"))
            rec.size_sqft = parse_number(m.group("sqft"))
            rec.ownership_pct = parse_number(m.group("pct"))
            v = parse_number(m.group("val"))
            rec.value_usd = v * 1e6 if v is not None else None
            p = page.number
            cits = {
                "asset_name": Citation(page=p, quote=m.group("name")),
                "size_sqft": Citation(page=p, quote=f"{m.group('sqft')} square foot"),
                "ownership_pct": Citation(page=p, quote=f"holds a {m.group('pct')}% interest"),
                "value_usd": Citation(page=p, quote=f"${m.group('val')} million"),
            }
            if m.group("metro"):
                rec.city = m.group("metro").strip()
                rec.location_precision = "metro"
                cits["city"] = Citation(page=p, quote=f"{rec.city} metro area")
            else:
                rec.address, rec.city, rec.state = m.group("addr"), m.group("city"), m.group("state")
                rec.location_precision = "street"
                cits["address"] = Citation(page=p, quote=f"{rec.address}, {rec.city}, {rec.state}")
                cits["city"] = cits["address"]
            rec.citations = cits
            records.append(rec)
    return records


# ---------------------------------------------------------------- Schedule III

ROW_ANCHOR = re.compile(r",\s([A-Z]{2})\s(\d{1,3})%")
DATE = re.compile(r"\d{2}/\d{2}/\d{4}")
GROSS_TOTAL = re.compile(r"([\d,]{3,})\s*\$?\s*\(\s*[\d,]+\s*\)\s+\d{4}")


def _split_name_city(chunk: str, state: str) -> tuple[str, str]:
    chunk = re.sub(r"\(\d+\)", " ", chunk)
    chunk = _join(chunk)
    for city in sorted(known_cities_for_state(state), key=len, reverse=True):
        if chunk.endswith(" " + city) or chunk == city:
            return _join(chunk[: -len(city)]), city
    words = chunk.split(" ")
    return " ".join(words[:-1]), words[-1]


def extract_schedule_iii(doc: ParsedDocument) -> list[AssetRecord]:
    records = []
    for page in doc.pages:
        text = _join(page.text)
        if "schedule iii" not in text.lower() and "accumulated depreciation" not in text.lower():
            continue
        anchors = list(ROW_ANCHOR.finditer(text))
        prev_end = 0
        for i, m in enumerate(anchors):
            before = text[prev_end:m.start()]
            dates = list(DATE.finditer(before))
            if dates:
                before = before[dates[-1].end():]
            elif "Date " in before:
                before = before[before.rfind("Date ") + 5:]
            words = before.strip().split(" ")
            before = " ".join(words[-8:])
            state, pct = m.group(1), float(m.group(2))
            name, city = _split_name_city(before, state)
            if not name:
                prev_end = m.end()
                continue
            seg_end = anchors[i + 1].start() if i + 1 < len(anchors) else len(text)
            segment = text[m.end():seg_end]
            g = GROSS_TOTAL.search(segment)
            rec = AssetRecord(doc_id=doc.doc_id, asset_name=name, city=city, state=state, ownership_pct=pct,
                              location_precision="city", asset_type="other")
            rec.citations = {"asset_name": Citation(page=page.number, quote=name),
                             "city": Citation(page=page.number, quote=f"{city}, {state}")}
            if g:
                rec.value_usd = float(g.group(1).replace(",", "")) * 1e3  # schedule is in thousands
                rec.citations["value_usd"] = Citation(page=page.number, quote=g.group(1))
                rec.flags.append("value_is_gross_cost")
            records.append(rec)
            prev_end = m.end()
    return records


# ---------------------------------------------------------------- entry point

def extract(doc: ParsedDocument) -> tuple[DocumentSummary, list[AssetRecord]]:
    summary = extract_summary(doc)
    records = extract_from_tables(doc)
    summary.doc_type = "fund_report_table"
    if not records:
        records = extract_from_narrative(doc)
        summary.doc_type = "fund_report_narrative"
    if not records:
        records = extract_schedule_iii(doc)
        summary.doc_type = "schedule_iii"
    if not records:
        summary.doc_type = "unknown"
    for r in records:
        r.fund_name = summary.fund_name
        r.report_date = summary.report_date
    summary.extractor = "heuristic"
    return summary, records
