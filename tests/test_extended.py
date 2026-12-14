"""The extended benchmark: quarter on quarter checks, prior report resolution, HTML, scanned and count checks."""
from assetlens.evaluate import evaluate, run_guard
from assetlens.pipeline import process


def test_value_jump_and_prior_report_resolution(extended):
    _, q1, _ = process(extended / "bluewater_2026q1.pdf")
    _, q2, trace = process(extended / "bluewater_2026q2.pdf", history=q1)
    jumped = [r for r in q2 if "value_jump" in r.flags]
    resolved = [r for r in q2 if "resolved_from_prior_report" in r.flags]
    assert len(jumped) == 1 and jumped[0].status == "review"
    assert len(resolved) == 1 and resolved[0].city == "Tampa" and resolved[0].location_precision == "street"
    assert any(t["step"] == "history" for t in trace)
    # without history the vague asset cannot be resolved
    _, alone, _ = process(extended / "bluewater_2026q2.pdf")
    assert any(r.status == "review" and "vague_location" in r.flags for r in alone)


def test_history_callable_is_resolved_lazily(extended):
    _, q1, _ = process(extended / "bluewater_2026q1.pdf")
    seen = {}

    def history(fund, date):
        seen["args"] = (fund, date)
        return q1

    _, q2, _ = process(extended / "bluewater_2026q2.pdf", history=history)
    assert seen["args"] == ("Bluewater Coastal Logistics Fund", "2026-06-30")
    assert any("value_jump" in r.flags for r in q2)


def test_ownership_typo_and_count_mismatch(extended):
    _, html_records, _ = process(extended / "summit_2026q2.html")
    bad = [r for r in html_records if "ownership_out_of_range" in r.flags]
    assert len(bad) == 1 and bad[0].ownership_pct == 150
    summary, _, _ = process(extended / "sunbelt_2026q2.pdf")
    assert "count_mismatch" in summary.flags


def test_extended_suite_meets_design_targets(extended):
    r = evaluate(extended)
    assert r["documents"] == 9 and r["totals"]["truth_assets"] == 123
    assert r["asset_recall"] >= 0.98
    assert r["field_accuracy_digital"] >= 0.95
    assert r["field_accuracy_scanned"] is None or r["field_accuracy_scanned"] >= 0.85
    assert r["citation_validity"] >= 0.99
    assert r["error_detection_recall"] >= 0.9
    assert r["false_flag_rate"] <= 0.1
    assert len(r["errors_by_type"]) == 8


def test_citation_guard_keeps_hallucinations_out_of_the_register(corpus):
    g = run_guard(corpus, hallucination=0.3)
    assert g["agent (full)"]["register_error_rate"] == 0.0
    assert g["no citation check"]["register_error_rate"] > 0.0
    assert g["single call baseline"]["register_error_rate"] > 0.0
