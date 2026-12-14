"""Generate a small synthetic corpus of private real estate fund reports.

Each fund gets one quarterly report PDF in a different layout, plus a ground
truth JSON file. A few errors are injected on purpose so the validator and the
review queue have something real to catch:

* harborline: stated total real estate value does not match the schedule
* cedar_ridge: two assets described only as "metro area"; one can be resolved
  from an appendix page, one cannot
* northgate: a misspelled city name
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

REPORT_DATE = "2026-06-30"
REPORT_DATE_TEXT = "June 30, 2026"

FUNDS = [
    {
        "key": "harborline",
        "name": "Harborline Industrial Partners II",
        "layout": "table_a",
        "types": ["industrial"],
        "cities": [("Houston", "TX"), ("Houston", "TX"), ("New Orleans", "LA"), ("Tampa", "FL"),
                   ("Miami", "FL"), ("Savannah", "GA"), ("Charleston", "SC"), ("Jacksonville", "FL"),
                   ("Mobile", "AL"), ("Corpus Christi", "TX"), ("Atlanta", "GA"), ("Dallas", "TX")],
        "suffixes": ["Logistics Center", "Distribution Park", "Commerce Center", "Industrial Park"],
        "value_range": (18, 95),
        "sqft_range": (150_000, 900_000),
    },
    {
        "key": "cedar_ridge",
        "name": "Cedar Ridge Residential Fund III",
        "layout": "narrative",
        "types": ["multifamily"],
        "cities": [("Los Angeles", "CA"), ("San Diego", "CA"), ("Sacramento", "CA"), ("Santa Rosa", "CA"),
                   ("Phoenix", "AZ"), ("Denver", "CO"), ("Boise", "ID"), ("Reno", "NV"),
                   ("Salt Lake City", "UT"), ("Portland", "OR"), ("Seattle", "WA"), ("Albuquerque", "NM")],
        "suffixes": ["Residences", "Apartments", "Commons", "Lofts"],
        "value_range": (35, 140),
        "sqft_range": (120_000, 450_000),
    },
    {
        "key": "northgate",
        "name": "Northgate Core Office Fund",
        "layout": "table_b",
        "types": ["office", "office", "retail"],
        "cities": [("New York", "NY"), ("Boston", "MA"), ("Philadelphia", "PA"), ("Chicago", "IL"),
                   ("Minneapolis", "MN"), ("Pittsburgh", "PA"), ("Columbus", "OH"), ("Washington", "DC"),
                   ("Baltimore", "MD"), ("Hartford", "CT"), ("Newark", "NJ"), ("Cleveland", "OH")],
        "suffixes": ["Tower", "Plaza", "Center", "Place"],
        "value_range": (60, 420),
        "sqft_range": (180_000, 1_200_000),
    },
]

NAME_WORDS = ["Harbor", "Bayou", "Magnolia", "Cypress", "Pelican", "Ridge", "Summit", "Canyon", "Juniper",
              "Aspen", "Meridian", "Liberty", "Granite", "Willow", "Desert Willow", "Sierra", "Cascade",
              "Riverside", "Lakeshore", "Foundry", "Keystone", "Union", "Hudson", "Commonwealth", "Parkview",
              "Ironwood", "Silverleaf", "Tidewater", "Prairie", "Northstar", "Oakmont", "Redwood", "Seaport",
              "Crescent", "Waterford", "Highland"]
STREETS = ["Harbor Road", "Commerce Street", "Industrial Boulevard", "Main Street", "Market Street",
           "Camelback Road", "Broadway", "Ocean Avenue", "Park Avenue", "Lake Street", "River Road",
           "Congress Avenue", "Central Avenue", "Pine Street", "Grand Avenue", "Washington Street"]
OWNERSHIP = [100, 100, 100, 90, 80, 51]


def _build_assets(fund: dict, rng: random.Random, used_names: set[str]) -> list[dict]:
    assets = []
    for i, (city, state) in enumerate(fund["cities"]):
        while True:
            name = f"{rng.choice(NAME_WORDS)} {rng.choice(fund['suffixes'])}"
            if name not in used_names:
                used_names.add(name)
                break
        lo, hi = fund["value_range"]
        value = round(rng.uniform(lo, hi), 1) * 1_000_000
        slo, shi = fund["sqft_range"]
        sqft = int(round(rng.uniform(slo, shi), -3))
        assets.append({
            "asset_name": name,
            "asset_type": rng.choice(fund["types"]),
            "address": f"{rng.randrange(100, 9900, 10)} {rng.choice(STREETS)}",
            "city": city,
            "state": state,
            "size_sqft": float(sqft),
            "value_usd": float(value),
            "ownership_pct": float(rng.choice(OWNERSHIP)),
        })
    return assets


def _styles():
    ss = getSampleStyleSheet()
    return ss["Title"], ss["Heading2"], ss["BodyText"]


def _cover(story, fund, total_text, count, date_text=REPORT_DATE_TEXT):
    title, h2, body = _styles()
    story.append(Paragraph(fund["name"], title))
    story.append(Paragraph(f"Quarterly report to limited partners for the period ended {date_text}", body))
    story.append(Spacer(1, 0.2 * inch))
    story.append(Paragraph("Portfolio summary", h2))
    story.append(Paragraph(f"Number of properties: {count}", body))
    story.append(Paragraph(f"Total real estate value: {total_text}", body))
    story.append(Spacer(1, 0.2 * inch))
    story.append(Paragraph("Market commentary", h2))
    story.append(Paragraph(
        "Leasing activity remained steady during the quarter. Capital markets conditions improved modestly, "
        "and the fund continued to focus on operational improvements across the portfolio. Insurance renewals "
        "were completed for most assets, with premiums rising in coastal markets.", body))
    story.append(PageBreak())


def _table(rows, col_widths):
    t = Table(rows, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return t


def _render_table_a(path: Path, fund, assets, stated_total):
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter))
    story = []
    _cover(story, fund, f"${stated_total:,.0f}", len(assets))
    _, h2, body = _styles()
    story.append(Paragraph("Schedule of real estate investments", h2))
    rows = [["Property", "Type", "Address", "City", "State", "Size (sq ft)", "Ownership", "Fair value (USD)"]]
    for a in assets:
        rows.append([a["asset_name"], a["asset_type"].title(), a["address"], a["city"], a["state"],
                     f"{a['size_sqft']:,.0f}", f"{a['ownership_pct']:.0f}%", f"${a['value_usd']:,.0f}"])
    story.append(_table(rows, [1.6 * inch, 0.8 * inch, 1.6 * inch, 1.1 * inch, 0.5 * inch, 0.9 * inch, 0.8 * inch, 1.2 * inch]))
    story.append(Spacer(1, 0.2 * inch))
    story.append(Paragraph("Fair values reflect independent appraisals as of quarter end.", body))
    doc.build(story)


def _render_table_b(path: Path, fund, assets, stated_total, typo_city):
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter))
    story = []
    _cover(story, fund, f"${stated_total / 1e6:,.1f} million", len(assets))
    _, h2, body = _styles()
    story.append(Paragraph("Investment holdings", h2))
    rows = [["Asset", "Sector", "Street address", "Location", "GLA (sf)", "Interest", "Value ($m)"]]
    for a in assets:
        city = typo_city.get(a["asset_name"], a["city"])
        rows.append([a["asset_name"], a["asset_type"].title(), a["address"], f"{city}, {a['state']}",
                     f"{a['size_sqft']:,.0f}", f"{a['ownership_pct']:.0f}%", f"{a['value_usd'] / 1e6:,.1f}"])
    story.append(_table(rows, [1.7 * inch, 0.8 * inch, 1.8 * inch, 1.5 * inch, 0.9 * inch, 0.7 * inch, 0.9 * inch]))
    doc.build(story)


def _render_narrative(path: Path, fund, assets, stated_total, vague: dict, appendix_names: list[str]):
    doc = SimpleDocTemplate(str(path), pagesize=letter)
    story = []
    _cover(story, fund, f"${stated_total / 1e6:,.1f} million", len(assets))
    _, h2, body = _styles()
    story.append(Paragraph("Property updates", h2))
    for a in assets:
        if a["asset_name"] in vague:
            where = f"located in the {vague[a['asset_name']]} metro area"
        else:
            where = f"located at {a['address']}, {a['city']}, {a['state']}"
        story.append(Paragraph(
            f"<b>{a['asset_name']}</b>. {a['asset_name']} is a {a['size_sqft']:,.0f} square foot "
            f"{a['asset_type']} property {where}. The fund holds a {a['ownership_pct']:.0f}% interest. "
            f"Appraised value at quarter end was ${a['value_usd'] / 1e6:,.1f} million.", body))
        story.append(Spacer(1, 0.12 * inch))
    story.append(PageBreak())
    story.append(Paragraph("Appendix A: Selected property addresses", h2))
    for a in assets:
        if a["asset_name"] in appendix_names:
            story.append(Paragraph(f"{a['asset_name']}: {a['address']}, {a['city']}, {a['state']}", body))
    doc.build(story)


def generate(out_dir: str | Path = "corpus", seed: int = 7, profile: str = "core") -> list[str]:
    """Write the synthetic corpus. profile="extended" adds the extended benchmark (see extended.py)."""
    written = _generate_core(out_dir, seed)
    if profile == "extended":
        from .extended import generate_extended

        written += generate_extended(out_dir, seed)
    return written


def _generate_core(out_dir: str | Path = "corpus", seed: int = 7) -> list[str]:
    out = Path(out_dir)
    (out / "ground_truth").mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    used: set[str] = set()
    written = []
    for fund in FUNDS:
        assets = _build_assets(fund, rng, used)
        doc_id = f"{fund['key']}_2026q2"
        true_total = sum(a["value_usd"] for a in assets)
        stated_total = true_total
        expected = {"doc_flags": [], "asset_flags": {}, "review_assets": []}
        path = out / f"{doc_id}.pdf"

        if fund["layout"] == "table_a":
            stated_total = true_total + 7_500_000  # injected error
            expected["doc_flags"].append("total_mismatch")
            _render_table_a(path, fund, assets, stated_total)
        elif fund["layout"] == "table_b":
            target = next(a for a in assets if a["city"] == "Pittsburgh")
            typo = {target["asset_name"]: "Pittsburg"}  # injected error
            expected["asset_flags"][target["asset_name"]] = ["city_fuzzy_match"]
            _render_table_b(path, fund, assets, stated_total, typo)
        else:
            phx = next(a for a in assets if a["city"] == "Phoenix")
            boi = next(a for a in assets if a["city"] == "Boise")
            vague = {phx["asset_name"]: "Phoenix", boi["asset_name"]: "Boise"}
            appendix = [phx["asset_name"]] + [a["asset_name"] for a in assets[:4]]
            expected["asset_flags"][phx["asset_name"]] = ["resolved_from_other_page"]
            expected["asset_flags"][boi["asset_name"]] = ["vague_location"]
            expected["review_assets"].append(boi["asset_name"])
            _render_narrative(path, fund, assets, stated_total, vague, appendix)

        truth = {
            "doc_id": doc_id,
            "fund_name": fund["name"],
            "report_date": REPORT_DATE,
            "layout": fund["layout"],
            "true_total_value_usd": true_total,
            "stated_total_value_usd": stated_total,
            "assets": assets,
            "expected": expected,
        }
        (out / "ground_truth" / f"{doc_id}.json").write_text(json.dumps(truth, indent=2))
        written.append(str(path))
    return written


if __name__ == "__main__":
    import sys

    for p in generate(profile=sys.argv[1] if len(sys.argv) > 1 else "core"):
        print("wrote", p)
