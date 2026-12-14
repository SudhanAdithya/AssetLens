"""Accounting and data quality checks that decide accept versus review.

Record checks run on each asset; document checks reconcile the schedule with
what the report states (totals, counts); history checks compare an asset with
the same fund's earlier quarters (consistent address and type, no unexplained
value jumps).
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Iterable, Optional

from .schema import AssetRecord, DocumentSummary

# Flags that stop a record from entering the register until a person approves it
REVIEW_FLAGS = {"citation_unverified", "vague_location", "geocode_failed", "ownership_out_of_range",
                "missing_value", "value_jump", "address_changed", "type_changed", "duplicate_asset",
                "size_out_of_range"}
# Flags that are recorded but auto accepted, with lower confidence
SOFT_FLAGS = {"city_fuzzy_match", "state_inferred", "resolved_from_other_page", "resolved_from_prior_report",
              "value_is_gross_cost", "repaired_citation", "new_since_prior", "county_crosswalk_approx",
              "geocode_city_centroid_fallback", "unsupported_field_removed"}

TOTAL_TOLERANCE = 0.005  # 0.5 percent
VALUE_JUMP = 0.25  # quarter on quarter change that needs a reviewer
MAX_SQFT = 10_000_000


def validate_document(summary: DocumentSummary, records: list[AssetRecord]) -> list[str]:
    flags = []
    values = [r.value_usd for r in records if r.value_usd is not None]
    if summary.stated_total_value_usd and values:
        total = sum(values)
        gap = abs(total - summary.stated_total_value_usd)
        if gap > TOTAL_TOLERANCE * summary.stated_total_value_usd:
            flags.append("total_mismatch")
    if summary.stated_asset_count is not None and summary.stated_asset_count != len(records):
        flags.append("count_mismatch")
    if not records:
        flags.append("no_assets_found")
    for f in flags:
        summary.add_flag(f)
    return flags


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _norm_addr(addr: Optional[str]) -> str:
    a = (addr or "").lower()
    for long, short in (("street", "st"), ("avenue", "ave"), ("road", "rd"), ("boulevard", "blvd"),
                        ("drive", "dr"), ("parkway", "pkwy")):
        a = re.sub(rf"\b{long}\b", short, a)
    return re.sub(r"[^a-z0-9]", "", a)


def check_duplicates(records: list[AssetRecord]) -> None:
    counts = Counter(_key(r.asset_name) for r in records)
    for r in records:
        if counts[_key(r.asset_name)] > 1:
            r.add_flag("duplicate_asset")


def check_history(records: list[AssetRecord], history: Iterable[AssetRecord],
                  summary: Optional[DocumentSummary] = None) -> list[str]:
    """Compare each asset with the latest earlier report of the same fund.

    Returns notes for the agent trace. History records must be from earlier
    report dates; anything else is ignored.
    """
    notes: list[str] = []
    current_date = next((r.report_date for r in records if r.report_date), None)
    prior: dict[str, AssetRecord] = {}
    for h in history:
        if not h.report_date or (current_date and h.report_date >= current_date):
            continue
        if summary and summary.fund_name and h.fund_name and h.fund_name != summary.fund_name:
            continue
        k = _key(h.asset_name)
        if k not in prior or (prior[k].report_date or "") < h.report_date:
            prior[k] = h
    if not prior:
        return notes
    seen = set()
    for r in records:
        k = _key(r.asset_name)
        p = prior.get(k)
        if p is None:
            r.add_flag("new_since_prior")
            continue
        seen.add(k)
        if r.value_usd and p.value_usd:
            change = (r.value_usd - p.value_usd) / p.value_usd
            if abs(change) > VALUE_JUMP:
                r.add_flag("value_jump")
                notes.append(f"{r.asset_name}: value moved {change:+.0%} since {p.report_date}")
        if r.address and p.address and _norm_addr(r.address) != _norm_addr(p.address):
            r.add_flag("address_changed")
            notes.append(f"{r.asset_name}: address differs from {p.report_date} ({p.address})")
        if r.asset_type != "other" and p.asset_type != "other" and r.asset_type != p.asset_type:
            r.add_flag("type_changed")
            notes.append(f"{r.asset_name}: type changed from {p.asset_type} to {r.asset_type}")
    dropped = [p.asset_name for k, p in prior.items() if k not in seen]
    if dropped and summary is not None:
        summary.add_flag("assets_dropped_since_prior")
        notes.append(f"{len(dropped)} asset(s) in the prior report are missing: {', '.join(dropped[:5])}")
    return notes


def validate_record(record: AssetRecord, citation_check: bool = True) -> AssetRecord:
    if record.ownership_pct is not None and not (0 < record.ownership_pct <= 100):
        record.add_flag("ownership_out_of_range")
    if record.value_usd is None:
        record.add_flag("missing_value")
    if record.size_sqft is not None and not (0 < record.size_sqft <= MAX_SQFT):
        record.add_flag("size_out_of_range")
    if citation_check and any(not c.verified for c in record.citations.values()):
        record.add_flag("citation_unverified")
    if record.location_precision in {"metro", "state", "unknown"}:
        record.add_flag("vague_location")

    hard = [f for f in record.flags if f in REVIEW_FLAGS]
    soft = [f for f in record.flags if f in SOFT_FLAGS]
    record.confidence = round(max(0.05, 1.0 - 0.1 * len(soft) - 0.35 * len(hard)), 2)
    if record.status != "rejected":
        record.status = "review" if hard else "accepted"
    return record
