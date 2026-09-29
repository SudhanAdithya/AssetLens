"""Accounting and data quality checks that decide accept versus review."""
from __future__ import annotations

from .schema import AssetRecord, DocumentSummary

# Flags that stop a record from entering the register until a person approves it
REVIEW_FLAGS = {"citation_unverified", "vague_location", "geocode_failed", "ownership_out_of_range", "missing_value"}
# Flags that are recorded but auto accepted, with lower confidence
SOFT_FLAGS = {"city_fuzzy_match", "state_inferred", "resolved_from_other_page", "value_is_gross_cost"}

TOTAL_TOLERANCE = 0.005  # 0.5 percent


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
        if f not in summary.flags:
            summary.flags.append(f)
    return flags


def validate_record(record: AssetRecord) -> AssetRecord:
    def add(flag):
        if flag not in record.flags:
            record.flags.append(flag)

    if record.ownership_pct is not None and not (0 < record.ownership_pct <= 100):
        add("ownership_out_of_range")
    if record.value_usd is None:
        add("missing_value")
    if any(not c.verified for c in record.citations.values()):
        add("citation_unverified")
    if record.location_precision in {"metro", "state", "unknown"}:
        add("vague_location")

    hard = [f for f in record.flags if f in REVIEW_FLAGS]
    soft = [f for f in record.flags if f in SOFT_FLAGS]
    record.confidence = round(max(0.05, 1.0 - 0.1 * len(soft) - 0.35 * len(hard)), 2)
    record.status = "review" if hard else "accepted"
    return record
