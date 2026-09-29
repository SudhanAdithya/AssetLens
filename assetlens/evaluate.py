"""Score the pipeline against the synthetic ground truth."""
from __future__ import annotations

import json
from pathlib import Path

from .pipeline import process
from .validate import REVIEW_FLAGS

NUMERIC_TOL = {"value_usd": 0.005, "size_sqft": 0.01, "ownership_pct": 0.0}
TEXT_FIELDS = ["asset_type", "city", "state"]


def _norm(name: str) -> str:
    return " ".join(name.lower().split())


def _num_ok(pred, true, tol) -> bool:
    if pred is None or true is None:
        return False
    return abs(pred - true) <= tol * abs(true) + 1e-9


def evaluate(corpus_dir: str | Path = "corpus", provider: str | None = None) -> dict:
    corpus = Path(corpus_dir)
    totals = {"truth_assets": 0, "found_assets": 0, "fields": 0, "fields_correct": 0, "citations": 0,
              "citations_verified": 0, "expected_flags": 0, "flags_caught": 0, "clean_assets": 0,
              "false_flags": 0, "records": 0, "accepted": 0}
    per_doc = []
    for gt_path in sorted((corpus / "ground_truth").glob("*.json")):
        gt = json.loads(gt_path.read_text())
        summary, records, _ = process(corpus / f"{gt['doc_id']}.pdf", provider)
        by_name = {_norm(r.asset_name): r for r in records}
        exp = gt["expected"]
        doc = {"doc_id": gt["doc_id"], "extractor": summary.extractor, "found": 0, "truth": len(gt["assets"]),
               "fields_correct": 0, "fields": 0}

        for f in exp["doc_flags"]:
            totals["expected_flags"] += 1
            totals["flags_caught"] += f in summary.flags

        for a in gt["assets"]:
            totals["truth_assets"] += 1
            rec = by_name.get(_norm(a["asset_name"]))
            expected_flags = exp["asset_flags"].get(a["asset_name"], [])
            for f in expected_flags:
                totals["expected_flags"] += 1
                totals["flags_caught"] += bool(rec) and f in rec.flags
            if rec is None:
                continue
            totals["found_assets"] += 1
            doc["found"] += 1
            for f in TEXT_FIELDS:
                ok = (getattr(rec, f) or "").lower() == str(a[f]).lower()
                totals["fields"] += 1; doc["fields"] += 1
                totals["fields_correct"] += ok; doc["fields_correct"] += ok
            for f, tol in NUMERIC_TOL.items():
                ok = _num_ok(getattr(rec, f), a[f], tol)
                totals["fields"] += 1; doc["fields"] += 1
                totals["fields_correct"] += ok; doc["fields_correct"] += ok
            if not expected_flags and a["asset_name"] not in exp["review_assets"]:
                totals["clean_assets"] += 1
                totals["false_flags"] += any(f in REVIEW_FLAGS for f in rec.flags)

        for r in records:
            totals["records"] += 1
            totals["accepted"] += r.status == "accepted"
            for c in r.citations.values():
                totals["citations"] += 1
                totals["citations_verified"] += c.verified
        per_doc.append(doc)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    return {
        "asset_recall": ratio(totals["found_assets"], totals["truth_assets"]),
        "field_accuracy": ratio(totals["fields_correct"], totals["fields"]),
        "citation_validity": ratio(totals["citations_verified"], totals["citations"]),
        "error_detection_recall": ratio(totals["flags_caught"], totals["expected_flags"]),
        "false_flag_rate": ratio(totals["false_flags"], totals["clean_assets"]),
        "straight_through_rate": ratio(totals["accepted"], totals["records"]),
        "totals": totals,
        "per_document": per_doc,
    }


def to_markdown(result: dict) -> str:
    rows = [("Asset recall", "asset_recall"), ("Field accuracy", "field_accuracy"),
            ("Citation validity", "citation_validity"), ("Error detection recall", "error_detection_recall"),
            ("False flag rate", "false_flag_rate"), ("Straight through rate", "straight_through_rate")]
    lines = ["| Metric | Value |", "| --- | --- |"]
    for label, key in rows:
        v = result[key]
        lines.append(f"| {label} | {'n/a' if v is None else f'{v:.1%}'} |")
    return "\n".join(lines)
