"""Typed records that flow through the pipeline.

The asset schema is frozen for v1 (see docs/ARCHITECTURE.md): every extracted
field can carry a Citation, and a record only enters the register once its
citations verify against the page text and its checks pass.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

ASSET_TYPES = ["office", "industrial", "multifamily", "retail", "hotel", "other"]
PRECISIONS = ["street", "city", "metro", "state", "unknown"]
EXTRACTED_FIELDS = ["asset_name", "asset_type", "address", "city", "state", "zip", "size_sqft", "value_usd",
                    "ownership_pct"]


class Citation(BaseModel):
    """Where a value came from: page number plus the exact source text."""

    page: int
    quote: str
    verified: bool = False
    score: float = 0.0  # 1.0 exact match, fuzzy ratio otherwise


class AssetRecord(BaseModel):
    asset_id: str = ""
    doc_id: str
    fund_name: Optional[str] = None
    asset_name: str
    asset_type: str = "other"
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None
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
    geocode_score: Optional[float] = None
    location_radius_km: Optional[float] = None  # uncertainty radius for metro/state level placements
    county_fips: Optional[str] = None
    flags: list[str] = Field(default_factory=list)
    status: str = "accepted"  # accepted | review | rejected
    extractor: Optional[str] = None

    @property
    def fund_share_usd(self) -> Optional[float]:
        if self.value_usd is None:
            return None
        pct = self.ownership_pct if self.ownership_pct is not None else 100.0
        return self.value_usd * pct / 100.0

    def add_flag(self, flag: str) -> None:
        if flag not in self.flags:
            self.flags.append(flag)


class Usage(BaseModel):
    """LLM usage for one document, for cost and latency reporting."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    images: int = 0
    cost_usd: float = 0.0


class DocumentSummary(BaseModel):
    doc_id: str
    source_path: str
    doc_type: str = "unknown"  # fund_report_table | fund_report_narrative | schedule_iii | llm
    fund_name: Optional[str] = None
    report_date: Optional[str] = None
    stated_total_value_usd: Optional[float] = None
    stated_asset_count: Optional[int] = None
    extractor: str = "heuristic"
    flags: list[str] = Field(default_factory=list)
    pages: int = 0
    scanned_pages: int = 0
    page_labels: dict[int, str] = Field(default_factory=dict)
    seconds: float = 0.0
    usage: Usage = Field(default_factory=Usage)

    def add_flag(self, flag: str) -> None:
        if flag not in self.flags:
            self.flags.append(flag)


class Word(BaseModel):
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


class Page(BaseModel):
    number: int  # 1 based
    text: str
    tables: list[list[list[Optional[str]]]] = Field(default_factory=list)
    source: str = "text"  # text | ocr | html
    label: str = "other"
    width: float = 0.0
    height: float = 0.0
    ocr_confidence: Optional[float] = None


class ParsedDocument(BaseModel):
    doc_id: str
    source_path: str
    pages: list[Page]
    file_type: str = "pdf"

    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages)

    def page(self, number: int) -> Optional[Page]:
        return next((p for p in self.pages if p.number == number), None)
