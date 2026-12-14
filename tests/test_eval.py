"""The core benchmark that the README and CV report: 3 funds, 36 assets, 3 layouts, 3 injected errors."""
import json

from assetlens.evaluate import evaluate, full_report, run_ablations


def test_core_suite_numbers(corpus):
    gts = [json.loads(p.read_text()) for p in (corpus / "ground_truth").glob("*.json")]
    assert len(gts) == 3 and sum(len(g["assets"]) for g in gts) == 36
    assert len({g["layout"] for g in gts}) == 3
    r = evaluate(corpus)
    assert r["asset_recall"] == 1.0
    assert r["field_accuracy"] >= 0.95
    assert r["citation_validity"] == 1.0
    assert r["error_detection_recall"] == 1.0
    assert r["false_flag_rate"] == 0.0
    assert r["totals"]["records"] - r["totals"]["accepted"] == 1  # one record held back for review


def test_ablations_show_what_each_step_adds(corpus):
    runs = run_ablations(corpus)
    assert runs["single call baseline"]["error_detection_recall"] < runs["agent (full)"]["error_detection_recall"]
    assert runs["no location search"]["error_detection_recall"] < 1.0
    md = full_report(runs["agent (full)"], runs)
    assert "Baseline and ablations" in md and "| agent (full) |" in md
