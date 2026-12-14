"""Parsing: tables, page stitching, HTML tables, OCR of scanned reports, page classification."""
import pytest

from assetlens.parse import classify_page, ocr_available, parse_with_notes
from assetlens.schema import Page
from assetlens.tables import map_header, value_multiplier


def test_header_mapping_handles_many_layouts():
    assert map_header(["Property Name", "Use", "Street", "City", "State", "Zip", "Rentable SF", "% Owned",
                       "Market Value"]) == {"asset_name": 0, "asset_type": 1, "address": 2, "city": 3, "state": 4,
                                            "zip": 5, "size_sqft": 6, "ownership_pct": 7, "value_usd": 8}
    m = map_header(["Investment", "Property type", "Property address", "RSF", "Fund interest", "Gross value ($000s)"])
    assert m["value_usd"] == 5 and m["address"] == 2
    assert value_multiplier("Gross value ($000s)") == 1e3 and value_multiplier("Value ($m)") == 1e6
    # OCR can misread a letter or two
    assert map_header(["Property", "Type", "Address", "Cily", "Siate", "Size (sq ft)"], fuzzy=True)["city"] == 3


def test_schedule_split_over_a_page_break_is_stitched(extended):
    doc, notes = parse_with_notes(extended / "bluewater_2026q1.pdf")
    assert any("continued the schedule" in n for n in notes)
    rows = sum(len(t) - 1 for p in doc.pages for t in p.tables)
    assert rows == 22


def test_html_tables_and_title_are_handled(extended):
    doc, _ = parse_with_notes(extended / "summit_2026q2.html")
    assert doc.file_type == "html" and doc.pages[0].tables
    assert doc.pages[0].text.startswith("Summit Peak Multifamily Fund")  # <title> is not body text
    assert len(doc.pages[0].tables[0]) == 13


@pytest.mark.skipif(not ocr_available(), reason="Tesseract is not installed")
def test_scanned_report_is_read_with_ocr(extended):
    doc, notes = parse_with_notes(extended / "lakefront_2026q2.pdf")
    assert all(p.source == "ocr" for p in doc.pages)
    assert all(p.ocr_confidence > 80 for p in doc.pages)
    table = doc.pages[1].tables[0]
    assert map_header(table[0], fuzzy=True)["value_usd"] == 7
    assert len(table) == 12  # header + 11 properties, footnote excluded


def test_page_classification():
    assert classify_page(Page(number=1, text="Schedule III Real estate and accumulated depreciation")) == "schedule_iii"
    assert classify_page(Page(number=1, text="Number of properties: 12\nTotal real estate value: $1 million")) \
        == "portfolio_summary"
    assert classify_page(Page(number=2, text="X is a 1 square foot industrial property. The fund holds a 1% interest."))\
        == "property_narrative"
