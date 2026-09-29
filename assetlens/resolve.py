"""Agent step: try to resolve vague locations by searching the rest of the document.

A fund report often says "located in the Phoenix metro area" in the body and
lists the street address in an appendix. Before sending a record to review,
the agent looks for the asset name elsewhere and pulls the address if found.
"""
from __future__ import annotations

import re

from .schema import AssetRecord, Citation, ParsedDocument

ADDRESS_AFTER_NAME = r"[:,\-]?\s+(?:located at\s+)?(\d+[^,\n]{2,60}),\s*([A-Za-z .]+?),\s*([A-Z]{2})\b"


def resolve_location(record: AssetRecord, doc: ParsedDocument) -> tuple[bool, str]:
    if record.location_precision not in {"metro", "state", "unknown"}:
        return False, "not needed"
    pattern = re.compile(re.escape(record.asset_name) + ADDRESS_AFTER_NAME)
    for page in doc.pages:
        text = re.sub(r"[ \t]+", " ", page.text)
        m = pattern.search(text)
        if m:
            record.address, record.city, record.state = m.group(1).strip(), m.group(2).strip(), m.group(3)
            record.location_precision = "street"
            quote = f"{m.group(1).strip()}, {m.group(2).strip()}, {m.group(3)}"
            record.citations["address"] = Citation(page=page.number, quote=quote)
            record.citations["city"] = record.citations["address"]
            record.flags.append("resolved_from_other_page")
            return True, f"found address on page {page.number}"
    return False, "no address found elsewhere in the document"
