"""The extended benchmark: 8 funds, 5 layouts, scanned and HTML documents, two quarters.

It adds five funds to the three core funds (generated unchanged, with their own
random stream, so the core corpus stays identical):

  bluewater   split schedule: one long table broken over a page with no repeated
              header, full address in one column, values in $000s. Two quarters.
              Q2 injects a 40% value jump and one asset given only as
              "Tampa Bay metro area" whose address is in the Q1 report.
  summit      HTML schedule (zip codes, rentable SF, % owned, market value).
              Injects an ownership share printed as 150%.
  lakefront   the core table layout, scanned (image only PDF). Clean.
  sunbelt     the core holdings layout. The cover states one more property than
              the schedule lists.
  prairie     the core narrative layout, scanned. Clean.

Each document has a ground truth JSON with the true values, the file name,
whether it is scanned, and the flags the pipeline is expected to raise.
"""
from __future__ import annotations

import json
import random
import tempfile
from pathlib import Path

from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.units import inch
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

from .generate import (OWNERSHIP, STREETS, _build_assets, _cover, _render_narrative, _render_table_a,
                       _render_table_b, _styles, _table)

Q1_DATE, Q1_TEXT = "2026-03-31", "March 31, 2026"
Q2_DATE, Q2_TEXT = "2026-06-30", "June 30, 2026"

EXT_FUNDS = [
    {"key": "bluewater", "name": "Bluewater Coastal Logistics Fund", "layout": "split_table",
     "types": ["industrial"], "suffixes": ["Logistics Center", "Distribution Park", "Commerce Center", "Port Center"],
     "cities": [("Galveston", "TX"), ("Corpus Christi", "TX"), ("Port Arthur", "TX"), ("Lake Charles", "LA"),
                ("Gulfport", "MS"), ("Biloxi", "MS"), ("Mobile", "AL"), ("Pensacola", "FL"), ("Panama City", "FL"),
                ("Tampa", "FL"), ("Fort Myers", "FL"), ("Naples", "FL"), ("Fort Lauderdale", "FL"),
                ("West Palm Beach", "FL"), ("Daytona Beach", "FL"), ("Jacksonville", "FL"), ("Savannah", "GA"),
                ("Charleston", "SC"), ("Myrtle Beach", "SC"), ("Wilmington", "NC"), ("Norfolk", "VA"),
                ("Baltimore", "MD")],
     "value_range": (14, 80), "sqft_range": (120_000, 750_000)},
    {"key": "summit", "name": "Summit Peak Multifamily Fund", "layout": "html_schedule",
     "types": ["multifamily"], "suffixes": ["Flats", "Residences", "Commons", "Village"],
     "cities": [("Boulder", "CO"), ("Colorado Springs", "CO"), ("Fort Collins", "CO"), ("Bend", "OR"),
                ("Flagstaff", "AZ"), ("Prescott", "AZ"), ("Missoula", "MT"), ("Bozeman", "MT"), ("Santa Fe", "NM"),
                ("Reno", "NV"), ("Redding", "CA"), ("Chico", "CA")],
     "value_range": (28, 110), "sqft_range": (90_000, 380_000)},
    {"key": "lakefront", "name": "Lakefront Urban Retail Fund", "layout": "table_a_scanned",
     "types": ["retail"], "suffixes": ["Marketplace", "Shopping Center", "Town Center", "Commons"],
     "cities": [("Milwaukee", "WI"), ("Madison", "WI"), ("Detroit", "MI"), ("Grand Rapids", "MI"),
                ("Indianapolis", "IN"), ("Cincinnati", "OH"), ("Toledo", "OH"), ("St. Louis", "MO"),
                ("Kansas City", "MO"), ("Omaha", "NE"), ("Des Moines", "IA")],
     "value_range": (22, 90), "sqft_range": (110_000, 520_000)},
    {"key": "sunbelt", "name": "Sunbelt Office Partners", "layout": "table_b",
     "types": ["office", "office", "office", "retail"], "suffixes": ["Tower", "Plaza", "Center", "Square"],
     "cities": [("Austin", "TX"), ("Nashville", "TN"), ("Charlotte", "NC"), ("Raleigh", "NC"), ("Orlando", "FL"),
                ("Scottsdale", "AZ"), ("Atlanta", "GA"), ("San Antonio", "TX"), ("Tempe", "AZ"),
                ("Birmingham", "AL")],
     "value_range": (45, 260), "sqft_range": (150_000, 900_000)},
    {"key": "prairie", "name": "Prairie Industrial Income Fund", "layout": "narrative_scanned",
     "types": ["industrial"], "suffixes": ["Distribution Center", "Logistics Park", "Industrial Center"],
     "cities": [("Louisville", "KY"), ("Memphis", "TN"), ("Oklahoma City", "OK"), ("Tulsa", "OK"),
                ("Wichita", "KS"), ("Little Rock", "AR"), ("Lincoln", "NE"), ("Fort Wayne", "IN"),
                ("Dayton", "OH"), ("Lexington", "KY")],
     "value_range": (12, 70), "sqft_range": (180_000, 1_000_000)},
]
ZIP_PREFIX = {"TX": "77", "LA": "70", "MS": "39", "AL": "36", "FL": "33", "GA": "31", "SC": "29", "NC": "28",
              "VA": "23", "MD": "21", "CO": "80", "OR": "97", "AZ": "86", "MT": "59", "NM": "87", "NV": "89",
              "CA": "96", "WI": "53", "MI": "49", "IN": "46", "OH": "45", "MO": "63", "NE": "68", "IA": "50",
              "TN": "37", "KY": "40", "OK": "73", "KS": "67", "AR": "72"}


def _zip(rng: random.Random, state: str) -> str:
    return f"{ZIP_PREFIX.get(state, '10')}{rng.randrange(100, 999):03d}"


def _truth(doc_id, fund, layout, date, file, assets, stated_total, expected, scanned=False, stated_count=None):
    return {"doc_id": doc_id, "fund_name": fund["name"], "report_date": date, "layout": layout, "file": file,
            "scanned": scanned, "suite": "extended",
            "true_total_value_usd": sum(a["value_usd"] for a in assets), "stated_total_value_usd": stated_total,
            "stated_asset_count": stated_count if stated_count is not None else len(assets),
            "assets": assets, "expected": expected}


# ------------------------------------------------------------------ layouts

def _render_split_table(path: Path, fund, assets, stated_total, date_text, location_override=None):
    """One long schedule that breaks across pages with no repeated header; values in $000s."""
    location_override = location_override or {}
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter))
    story = []
    _cover(story, fund, f"${stated_total / 1e6:,.1f} million", len(assets), date_text)
    _, h2, body = _styles()
    story.append(Paragraph("Leasing and operations", h2))
    story.append(Paragraph(
        "Port volumes along the Gulf and South Atlantic remained above last year. Occupancy across the portfolio "
        "averaged 94 percent, and two lease renewals were signed at higher rents. The manager continued roof and "
        "drainage upgrades at several coastal sites ahead of the hurricane season.", body))
    story.append(Spacer(1, 1.6 * inch))
    story.append(Paragraph("Property schedule", h2))
    rows = [["Investment", "Property type", "Property address", "RSF", "Fund interest", "Gross value ($000s)"]]
    for a in assets:
        where = location_override.get(a["asset_name"]) or f"{a['address']}, {a['city']}, {a['state']} {a['zip']}"
        rows.append([a["asset_name"], a["asset_type"].title(), where, f"{a['size_sqft']:,.0f}",
                     f"{a['ownership_pct']:.0f}%", f"{a['value_usd'] / 1e3:,.0f}"])
    t = _table(rows, [1.9 * inch, 1.0 * inch, 3.1 * inch, 0.9 * inch, 0.9 * inch, 1.3 * inch])
    t.repeatRows = 0  # the continuation page has no header: the parser must stitch it
    story.append(t)
    doc.build(story)


def _render_html(path: Path, fund, assets, stated_total, date_text, ownership_text=None):
    ownership_text = ownership_text or {}
    rows = []
    for a in assets:
        own = ownership_text.get(a["asset_name"], f"{a['ownership_pct']:.0f}%")
        rows.append(
            f"<tr><td>{a['asset_name']}</td><td>{a['asset_type'].title()}</td><td>{a['address']}</td>"
            f"<td>{a['city']}</td><td>{a['state']}</td><td>{a['zip']}</td><td>{a['size_sqft']:,.0f}</td>"
            f"<td>{own}</td><td>${a['value_usd']:,.0f}</td></tr>")
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{fund['name']} quarterly report</title>
<style>body{{font-family:Georgia,serif;max-width:900px;margin:2rem auto}} td,th{{padding:4px 8px;border-bottom:1px solid #ccc}}</style>
</head><body>
<h1>{fund['name']}</h1>
<p>Quarterly report to limited partners for the period ended {date_text}</p>
<h2>Portfolio summary</h2>
<p>Number of properties: {len(assets)}</p>
<p>Total real estate value: ${stated_total / 1e6:,.1f} million</p>
<h2>Market commentary</h2>
<p>Rent growth in mountain markets slowed but stayed positive. Insurance costs for properties near the
wildland urban interface rose again at renewal, and the manager completed defensible space work at three sites.</p>
<h2>Schedule of investments</h2>
<table>
<thead><tr><th>Property Name</th><th>Use</th><th>Street</th><th>City</th><th>State</th><th>Zip</th>
<th>Rentable SF</th><th>% Owned</th><th>Market Value</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table>
<p>Market values reflect the manager's quarter end valuation.</p>
</body></html>
"""
    path.write_text(html)


# ------------------------------------------------------------------ generator

def generate_extended(out_dir: str | Path, seed: int = 7) -> list[str]:
    out = Path(out_dir)
    gt_dir = out / "ground_truth"
    gt_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed * 1000 + 13)
    # avoid the core funds' names only (not whatever else is in the folder), so output is deterministic
    from .generate import FUNDS

    used = {a["asset_name"] for f in FUNDS
            for a in json.loads((gt_dir / f"{f['key']}_2026q2.json").read_text())["assets"]}
    written = []
    funds = {f["key"]: f for f in EXT_FUNDS}

    def build(fund):
        assets = _build_assets(fund, rng, used)
        for a in assets:
            a["zip"] = _zip(rng, a["state"])
        return assets

    def write_gt(truth):
        (gt_dir / f"{truth['doc_id']}.json").write_text(json.dumps(truth, indent=2))

    # bluewater: two quarters
    f = funds["bluewater"]
    q2 = build(f)
    q1 = []
    jump = q2[5]
    vague = next(a for a in q2 if a["city"] == "Tampa")
    for a in q2:
        prior = dict(a)
        growth = 1.4 if a is jump else rng.uniform(0.98, 1.03)
        prior["value_usd"] = float(round(a["value_usd"] / growth / 1e5) * 1e5)
        q1.append(prior)
    total_q1 = sum(a["value_usd"] for a in q1)
    _render_split_table(out / "bluewater_2026q1.pdf", f, q1, total_q1, Q1_TEXT)
    write_gt(_truth("bluewater_2026q1", f, "split_table", Q1_DATE, "bluewater_2026q1.pdf", q1, total_q1,
                    {"doc_flags": [], "asset_flags": {}, "review_assets": []}))
    total_q2 = sum(a["value_usd"] for a in q2)
    _render_split_table(out / "bluewater_2026q2.pdf", f, q2, total_q2, Q2_TEXT,
                        location_override={vague["asset_name"]: "Tampa Bay metro area"})
    write_gt(_truth("bluewater_2026q2", f, "split_table", Q2_DATE, "bluewater_2026q2.pdf", q2, total_q2,
                    {"doc_flags": [], "asset_flags": {jump["asset_name"]: ["value_jump"],
                                                      vague["asset_name"]: ["resolved_from_prior_report"]},
                     "review_assets": [jump["asset_name"]]}))
    written += [str(out / "bluewater_2026q1.pdf"), str(out / "bluewater_2026q2.pdf")]

    # summit: HTML with an ownership typo (true 50%, printed 150%)
    f = funds["summit"]
    assets = build(f)
    typo = assets[3]
    typo["ownership_pct"] = 50.0
    total = sum(a["value_usd"] for a in assets)
    _render_html(out / "summit_2026q2.html", f, assets, total, Q2_TEXT, ownership_text={typo["asset_name"]: "150%"})
    write_gt(_truth("summit_2026q2", f, "html_schedule", Q2_DATE, "summit_2026q2.html", assets, total,
                    {"doc_flags": [], "asset_flags": {typo["asset_name"]: ["ownership_out_of_range"]},
                     "review_assets": [typo["asset_name"]]}))
    written.append(str(out / "summit_2026q2.html"))

    # lakefront: scanned core table layout, clean
    from .scan import scan_pdf

    f = funds["lakefront"]
    assets = build(f)
    total = sum(a["value_usd"] for a in assets)
    with tempfile.TemporaryDirectory() as tmp:
        digital = Path(tmp) / "lakefront.pdf"
        _render_table_a(digital, dict(f, layout="table_a"), assets, total)
        scan_pdf(digital, out / "lakefront_2026q2.pdf", seed=seed + 1)
    write_gt(_truth("lakefront_2026q2", f, "table_a", Q2_DATE, "lakefront_2026q2.pdf", assets, total,
                    {"doc_flags": [], "asset_flags": {}, "review_assets": []}, scanned=True))
    written.append(str(out / "lakefront_2026q2.pdf"))

    # sunbelt: holdings layout, the cover counts one property too many
    f = funds["sunbelt"]
    assets = build(f)
    total = sum(a["value_usd"] for a in assets)
    path = out / "sunbelt_2026q2.pdf"
    _render_table_b_count(path, f, assets, total, stated_count=len(assets) + 1)
    write_gt(_truth("sunbelt_2026q2", f, "table_b", Q2_DATE, "sunbelt_2026q2.pdf", assets, total,
                    {"doc_flags": ["count_mismatch"], "asset_flags": {}, "review_assets": []},
                    stated_count=len(assets) + 1))
    written.append(str(path))

    # prairie: scanned narrative, clean
    f = funds["prairie"]
    assets = build(f)
    total = sum(a["value_usd"] for a in assets)
    with tempfile.TemporaryDirectory() as tmp:
        digital = Path(tmp) / "prairie.pdf"
        _render_narrative(digital, dict(f, layout="narrative"), assets, total, vague={},
                          appendix_names=[a["asset_name"] for a in assets[:3]])
        scan_pdf(digital, out / "prairie_2026q2.pdf", seed=seed + 2)
    write_gt(_truth("prairie_2026q2", f, "narrative", Q2_DATE, "prairie_2026q2.pdf", assets, total,
                    {"doc_flags": [], "asset_flags": {}, "review_assets": []}, scanned=True))
    written.append(str(out / "prairie_2026q2.pdf"))
    return written


def _render_table_b_count(path: Path, fund, assets, stated_total, stated_count):
    """The holdings layout with a stated property count that differs from the schedule."""
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter))
    story = []
    _cover(story, fund, f"${stated_total / 1e6:,.1f} million", stated_count)
    _, h2, _ = _styles()
    story.append(Paragraph("Investment holdings", h2))
    rows = [["Asset", "Sector", "Street address", "Location", "GLA (sf)", "Interest", "Value ($m)"]]
    for a in assets:
        rows.append([a["asset_name"], a["asset_type"].title(), a["address"], f"{a['city']}, {a['state']}",
                     f"{a['size_sqft']:,.0f}", f"{a['ownership_pct']:.0f}%", f"{a['value_usd'] / 1e6:,.1f}"])
    story.append(_table(rows, [1.7 * inch, 0.8 * inch, 1.8 * inch, 1.5 * inch, 0.9 * inch, 0.7 * inch, 0.9 * inch]))
    doc.build(story)


__all__ = ["generate_extended", "EXT_FUNDS", "OWNERSHIP", "STREETS", "PageBreak", "_render_table_b"]
