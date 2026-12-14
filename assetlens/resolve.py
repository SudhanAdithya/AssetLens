"""Agent step: resolve vague locations before sending a record to review.

A fund report often says "located in the Phoenix metro area" in the body and
lists the street address in an appendix, or gave the address in an earlier
quarter. Before routing to a person, the agent searches the rest of the
document for the asset name followed by an address, then the fund's prior
reports in the register.
"""
from __future__ import annotations

import re
from typing import Iterable

from .schema import AssetRecord, Citation, ParsedDocument

ADDRESS_AFTER_NAME = r"[:,\-]?\s+(?:located at\s+)?(\d+[^,\n]{2,60}),\s*([A-Za-z .]+?),\s*([A-Z]{2})\b(?:\s+(\d{5}))?"
VAGUE = {"metro", "state", "unknown"}


def resolve_in_document(record: AssetRecord, doc: ParsedDocument) -> tuple[bool, str]:
    pattern = re.compile(re.escape(record.asset_name) + ADDRESS_AFTER_NAME)
    for page in doc.pages:
        text = re.sub(r"[ \t]+", " ", page.text)
        m = pattern.search(text)
        if m:
            record.address, record.city, record.state = m.group(1).strip(), m.group(2).strip(), m.group(3)
            if m.group(4):
                record.zip = m.group(4)
            record.location_precision = "street"
            quote = f"{m.group(1).strip()}, {m.group(2).strip()}, {m.group(3)}"
            record.citations["address"] = Citation(page=page.number, quote=quote)
            record.citations["city"] = record.citations["address"]
            record.add_flag("resolved_from_other_page")
            return True, f"found address on page {page.number}"
    return False, "no address found elsewhere in the document"


def resolve_from_history(record: AssetRecord, history: Iterable[AssetRecord]) -> tuple[bool, str]:
    key = re.sub(r"[^a-z0-9]", "", record.asset_name.lower())
    for h in sorted(history, key=lambda h: h.report_date or "", reverse=True):
        if h.location_precision != "street" or not h.address:
            continue
        if re.sub(r"[^a-z0-9]", "", h.asset_name.lower()) != key:
            continue
        if record.fund_name and h.fund_name and record.fund_name != h.fund_name:
            continue
        if record.city and h.city and not _same_metro(record.city, h.city):
            continue  # the vague mention names a different metro: do not trust the match
        record.address, record.city, record.state, record.zip = h.address, h.city, h.state, h.zip
        record.location_precision = "street"
        record.citations.pop("address", None)  # the address is not printed in this document
        record.add_flag("resolved_from_prior_report")
        return True, f"took the street address from the {h.report_date} report ({h.doc_id})"
    return False, "no street address in prior reports"


def _same_metro(mention: str, city: str) -> bool:
    from .geo import METRO_ALIASES

    m, c = mention.lower().strip(), city.lower().strip()
    principal = METRO_ALIASES.get(m, (mention, None))[0].lower()
    return c in {m, principal} or m.startswith(c) or c.startswith(principal)


def resolve_location(record: AssetRecord, doc: ParsedDocument,
                     history: Iterable[AssetRecord] = ()) -> tuple[bool, str]:
    if record.location_precision not in VAGUE:
        return False, "not needed"
    ok, why = resolve_in_document(record, doc)
    if ok:
        return ok, why
    ok2, why2 = resolve_from_history(record, list(history))
    if ok2:
        return ok2, why2
    return False, f"{why}; {why2}" if history else why
