from pathlib import Path

from assetlens.citations import quote_on_page
from assetlens.evaluate import evaluate
from assetlens.pipeline import process
from assetlens.risk import portfolio_exposure, run_scenario

FIXTURE = Path(__file__).parent / "fixtures" / "kbs_reit_iii_schedule_iii_excerpt.txt"


def test_table_report_flags_total_mismatch(corpus):
    summary, records, _ = process(corpus / "harborline_2026q2.pdf")
    assert len(records) == 12
    assert "total_mismatch" in summary.flags
    assert all(r.citations["value_usd"].verified for r in records)


def test_agent_resolves_one_vague_location_and_routes_the_other(corpus):
    _, records, trace = process(corpus / "cedar_ridge_2026q2.pdf")
    resolved = [r for r in records if "resolved_from_other_page" in r.flags]
    review = [r for r in records if r.status == "review"]
    assert len(resolved) == 1 and resolved[0].city == "Phoenix"
    assert len(review) == 1 and "vague_location" in review[0].flags
    assert any(t["step"] == "resolve" for t in trace)


def test_city_typo_is_corrected(corpus):
    _, records, _ = process(corpus / "northgate_2026q2.pdf")
    fixed = [r for r in records if "city_fuzzy_match" in r.flags]
    assert len(fixed) == 1 and fixed[0].city == "Pittsburgh"
    assert all(r.value_usd > 1e6 for r in records)  # $m column converted


def test_schedule_iii_real_filing_excerpt():
    summary, records, _ = process(FIXTURE)
    assert summary.doc_type == "schedule_iii"
    names = {r.asset_name: r for r in records}
    assert names["Town Center"].city == "Plano" and names["Town Center"].value_usd == 143_310_000
    assert names["Gateway Tech Center"].city == "Salt Lake City"
    assert names["60 South Sixth"].value_usd == 115_520_000


def test_citation_check_rejects_invented_quotes():
    page = "Keystone Distribution Park Industrial 3840 Commerce Street Houston TX"
    assert quote_on_page("3840 Commerce Street", page)
    assert not quote_on_page("9999 Imaginary Lane", page)


def test_exposure_and_scenario(corpus):
    records = []
    for name in ["harborline", "cedar_ridge", "northgate"]:
        records += process(corpus / f"{name}_2026q2.pdf")[1]
    exp = portfolio_exposure(records)
    assert exp["by_hazard"]["hurricane"]["high"] > 0
    assert exp["by_hazard"]["wildfire"]["stress_loss_usd"] > 0
    run = run_scenario("gulf_landfall_houston", records)
    assert run["assets_in_path"] >= 2
    assert all(h["state"] in {"TX", "LA"} for h in run["hits"])


def test_eval_meets_baseline(corpus):
    result = evaluate(corpus)
    assert result["asset_recall"] == 1.0
    assert result["field_accuracy"] >= 0.95
    assert result["error_detection_recall"] == 1.0
    assert result["false_flag_rate"] == 0.0
