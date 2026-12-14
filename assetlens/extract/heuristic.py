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
from ..tables import map_header, value_multiplier
from ..states import normalize_state

TYPE_WORDS = {
    "industrial": "industrial", "logistics": "industrial", "warehouse": "industrial",
    "office": "office", "multifamily": "multifamily", "residential": "multifamily", "apartment": "multifamily",
    "retail": "retail", "shopping": "retail", "hotel": "hotel", "hospitality": "hotel",
    "distribution": "industrial", "flex": "industrial", "lodging": "hotel", "mixed": "other",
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
    m = re.search(rf"(?:period ended|quarter ended|as of|as at) ({MONTHS}) (\d{{1,2}}),? (\d{{4}})", full, re.I)
    if m:
        summary.report_date = datetime.strptime(" ".join(m.groups()).title(), "%B %d %Y").date().isoformat()
    m = re.search(r"Number of (?:properties|assets|investments):?\s*(\d+)", full, re.I)
    if m:
        summary.stated_asset_count = int(m.group(1))
    m = re.search(r"Total (?:real estate|property|portfolio|gross asset) value:?\s*\$\s?([\d,\.]+)\s*"
                  r"(million|billion|thousand)?", full, re.I)
    if m:
        val = float(m.group(1).replace(",", ""))
        mult = {"million": 1e6, "billion": 1e9, "thousand": 1e3}.get((m.group(2) or "").lower(), 1)
        summary.stated_total_value_usd = val * mult
    return summary


# ---------------------------------------------------------------- tables

ZIP = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
METRO = re.compile(r"^(?:the )?([A-Za-z .'-]+?) (?:metro(?:politan)?(?: area)?|MSA)$", re.I)


def _split_location(loc: str) -> tuple[str, Optional[str], Optional[str]]:
    """'Houston, TX 77029' -> ('Houston', 'TX', '77029'); 'Houston, Texas' -> ('Houston', 'TX', None)."""
    zip_code = None
    mz = ZIP.search(loc)
    if mz and mz.end() == len(loc.rstrip()):
        zip_code = mz.group(1)
        loc = loc[: mz.start()].rstrip(" ,")
    m = re.match(r"(.+?),\s*([A-Za-z .]{2,20})$", loc)
    if m:
        st = normalize_state(m.group(2))
        if st:
            return m.group(1).strip(), st, zip_code
    return loc.strip(), None, zip_code


def extract_from_tables(doc: ParsedDocument) -> list[AssetRecord]:
    records: list[AssetRecord] = []
    for page in doc.pages:
        fuzzy = page.source == "ocr"
        for table in page.tables:
            if len(table) < 2:
                continue
            mapping = map_header(table[0], fuzzy=fuzzy)
            if "asset_name" not in mapping or len(mapping) < 4:
                continue
            mult = value_multiplier(table[0][mapping["value_usd"]] or "") if "value_usd" in mapping else 1.0
            for row in table[1:]:
                def cell(f, row=row, mapping=mapping):
                    if f not in mapping or mapping[f] >= len(row):
                        return None
                    v = (row[mapping[f]] or "").strip()
                    return v or None

                name = cell("asset_name")
                if not name or re.match(r"(sub)?total\b", name.lower()):
                    continue
                rec = AssetRecord(doc_id=doc.doc_id, asset_name=_join(name))
                cits: dict[str, Citation] = {"asset_name": Citation(page=page.number, quote=_join(name))}
                if cell("asset_type"):
                    rec.asset_type = normalize_type(cell("asset_type"))
                    cits["asset_type"] = Citation(page=page.number, quote=_join(cell("asset_type")))
                if cell("address"):
                    addr = _join(cell("address"))
                    # some schedules put the whole location in the address column
                    m = re.match(r"(\d+[^,]+),\s*(.+)$", addr)
                    if m and not cell("city") and not cell("location"):
                        city, st, z = _split_location(m.group(2))
                        if st:
                            rec.city, rec.state, rec.zip = city, st, z
                            cits["city"] = Citation(page=page.number, quote=m.group(2))
                            addr = m.group(1).strip()
                    rec.address = addr
                    cits["address"] = Citation(page=page.number, quote=addr)
                if cell("city"):
                    rec.city = _join(cell("city"))
                    cits["city"] = Citation(page=page.number, quote=rec.city)
                if cell("state"):
                    rec.state = normalize_state(cell("state")) or cell("state").upper()[:2]
                    cits["state"] = Citation(page=page.number, quote=cell("state"))
                if cell("zip"):
                    mz = ZIP.search(cell("zip"))
                    if mz:
                        rec.zip = mz.group(1)
                        cits["zip"] = Citation(page=page.number, quote=cell("zip"))
                if cell("location") and not rec.city:
                    loc = _join(cell("location"))
                    rec.city, st, z = _split_location(loc)
                    rec.state = rec.state or st
                    rec.zip = rec.zip or z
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
                vague = METRO.match(rec.address or "") or (not rec.address and METRO.match(rec.city or ""))
                if vague:
                    quote = vague.group(0)
                    rec.address = None
                    rec.city = vague.group(1).strip()
                    rec.location_precision = "metro"
                    cits.pop("address", None)
                    cits["city"] = Citation(page=page.number, quote=quote)
                rec.citations = cits
                records.append(rec)
    return records


# ---------------------------------------------------------------- narrative

NARRATIVE = re.compile(
    r"(?P<name>[A-Z][A-Za-z0-9' ]+?) ?\. (?P=name) is an? (?P<sqft>[\d,]+) square foot (?P<type>[a-z]+) property "
    r"(?:located at (?P<addr>[^,]+), (?P<city>[^,]+), (?P<state>[A-Z]{2})(?: (?P<zip>\d{5}))?"
    r"|located in the (?P<metro>[A-Za-z .]+?) metro area) ?\. "
    r"The fund holds an? (?P<pct>[\d.]+) ?% interest ?\. Appraised value at quarter end was "
    r"\$ ?(?P<val>[\d,.]+) million ?\."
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
                "asset_type": Citation(page=p, quote=f"{m.group('type')} property"),
                "size_sqft": Citation(page=p, quote=f"{m.group('sqft')} square foot"),
                "ownership_pct": Citation(page=p, quote=f"{m.group('pct')}% interest"),
                "value_usd": Citation(page=p, quote=f"{m.group('val')} million"),
            }
            if m.group("metro"):
                rec.city = m.group("metro").strip()
                rec.location_precision = "metro"
                cits["city"] = Citation(page=p, quote=f"{rec.city} metro area")
            else:
                rec.address, rec.city, rec.state = m.group("addr"), m.group("city"), m.group("state")
                rec.zip = m.group("zip")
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
        r.extractor = "heuristic"
    summary.extractor = "heuristic"
    return summary, records
