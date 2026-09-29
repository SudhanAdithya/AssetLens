"""Typed records that flow through the pipeline."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

ASSET_TYPES = ["office", "industrial", "multifamily", "retail", "hotel", "other"]
PRECISIONS = ["street", "city", "metro", "state", "unknown"]


class Citation(BaseModel):
    """Where a value came from: page number plus the exact source text."""

    page: int
    quote: str
    verified: bool = False


class AssetRecord(BaseModel):
    asset_id: str = ""
    doc_id: str
    fund_name: Optional[str] = None
    asset_name: str
    asset_type: str = "other"
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    location_precision: str = "unknown"
    size_sqft: Optional[float] = None
    value_usd: Optional[float] = None
    ownership_pct: Optional[float] = None
    report_date: Optional[str] = None
    citations: dict[str, Citation] = Field(default_factory=dict)
    confidence: float = 1.0
    lat: Optional[float] = None
    lon: Optional[float] = None
    geocode_method: Optional[str] = None
    flags: list[str] = Field(default_factory=list)
    status: str = "accepted"  # accepted | review

    @property
    def fund_share_usd(self) -> Optional[float]:
        if self.value_usd is None:
            return None
        pct = self.ownership_pct if self.ownership_pct is not None else 100.0
        return self.value_usd * pct / 100.0


class DocumentSummary(BaseModel):
    doc_id: str
    source_path: str
    doc_type: str = "unknown"  # fund_report_table | fund_report_narrative | schedule_iii
    fund_name: Optional[str] = None
    report_date: Optional[str] = None
    stated_total_value_usd: Optional[float] = None
    stated_asset_count: Optional[int] = None
    extractor: str = "heuristic"
    flags: list[str] = Field(default_factory=list)


class Page(BaseModel):
    number: int  # 1 based
    text: str
    tables: list[list[list[Optional[str]]]] = Field(default_factory=list)


class ParsedDocument(BaseModel):
    doc_id: str
    source_path: str
    pages: list[Page]

    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages)
