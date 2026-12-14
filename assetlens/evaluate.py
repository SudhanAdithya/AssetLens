"""Score the agent against synthetic ground truth, with a baseline and ablations.

Metrics (targets are the starting goals from the design doc):

  asset recall              truth assets found                          98%
  field accuracy            type, city, state, size, value, ownership   95% digital, 85% scanned
  citation validity         quotes found on their cited page            99%
  error detection recall    injected errors flagged                     90%
  false flag rate           correct records of clean assets sent to review  under 10%
  straight through rate     records accepted with no human review
  register error rate       wrong fields among ACCEPTED records: what gets past the agent
  geocode accuracy          placed within 250 m of the true city location (synthetic street addresses
                            are fictional, so this measures city level placement)
  cost and latency          seconds, tokens and dollars per document

Documents are processed in report date order and each fund's earlier reports
are passed to the agent as history, as they would be in the register.
"""
from __future__ import annotations

import json
import os
import statistics
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .agent import AgentConfig
from .geo import _places, haversine_km
from .pipeline import process
from .validate import REVIEW_FLAGS

NUMERIC_TOL = {"value_usd": 0.005, "size_sqft": 0.01, "ownership_pct": 0.0}
TEXT_FIELDS = ["asset_type", "city", "state"]
TARGETS = {"asset_recall": 0.98, "field_accuracy_digital": 0.95, "field_accuracy_scanned": 0.85,
           "citation_validity": 0.99, "error_detection_recall": 0.90, "false_flag_rate": 0.10,
           "geocode_accuracy_250m": 0.90}


def _norm(name: str) -> str:
    return " ".join(name.lower().split())


def _num_ok(pred, true, tol) -> bool:
    if pred is None or true is None:
        return False
    return abs(pred - true) <= tol * abs(true) + 1e-9


def _ratio(a, b):
    return round(a / b, 4) if b else None


def load_ground_truth(corpus: Path) -> list[dict]:
    gts = [json.loads(p.read_text()) for p in sorted((corpus / "ground_truth").glob("*.json"))]
    return sorted(gts, key=lambda g: (g.get("report_date") or "", g["doc_id"]))


def evaluate(corpus_dir: str | Path = "corpus", provider: str | None = None,
             config: Optional[AgentConfig] = None, label: str = "agent") -> dict:
    corpus = Path(corpus_dir)
    cfg = config or AgentConfig(provider=provider or os.getenv("ASSETLENS_LLM", "heuristic"))
    t = {k: 0 for k in ("truth_assets", "found_assets", "fields", "fields_correct", "fields_digital",
                        "fields_digital_correct", "fields_scanned", "fields_scanned_correct", "citations",
                        "citations_verified", "expected_flags", "flags_caught", "clean_assets", "false_flags",
                        "records", "accepted", "accepted_fields", "accepted_wrong", "extra_records",
                        "geocoded", "geocode_within_250m", "input_tokens", "output_tokens", "llm_calls")}
    t["cost_usd"] = 0.0
    by_type: dict[str, list[int]] = {}
    geo_err: list[float] = []
    seconds: list[float] = []
    per_doc = []
    history = []
    places = _places()
    for gt in load_ground_truth(corpus):
        path = corpus / gt.get("file", f"{gt['doc_id']}.pdf")
        t0 = time.time()
        summary, records, _ = process(path, config=cfg, history=history)
        seconds.append(time.time() - t0)
        history += [r for r in records if r.status != "rejected"]
        by_name = {_norm(r.asset_name): r for r in records}
        truth_names = {_norm(a["asset_name"]) for a in gt["assets"]}
        exp = gt["expected"]
        scanned = bool(gt.get("scanned"))
        doc = {"doc_id": gt["doc_id"], "layout": gt.get("layout"), "scanned": scanned,
               "file_type": path.suffix.lstrip("."), "extractor": summary.extractor, "found": 0,
               "truth": len(gt["assets"]), "fields_correct": 0, "fields": 0, "expected_flags": 0,
               "flags_caught": 0, "in_review": sum(r.status == "review" for r in records),
               "seconds": round(seconds[-1], 2)}
        u = summary.usage
        t["input_tokens"] += u.input_tokens
        t["output_tokens"] += u.output_tokens
        t["llm_calls"] += u.calls
        t["cost_usd"] += u.cost_usd

        for f in exp["doc_flags"]:
            hit = f in summary.flags
            t["expected_flags"] += 1
            t["flags_caught"] += hit
            doc["expected_flags"] += 1
            doc["flags_caught"] += hit
            by_type.setdefault(f, [0, 0])
            by_type[f][0] += 1
            by_type[f][1] += hit

        for a in gt["assets"]:
            t["truth_assets"] += 1
            rec = by_name.get(_norm(a["asset_name"]))
            expected_flags = exp["asset_flags"].get(a["asset_name"], [])
            for f in expected_flags:
                hit = bool(rec) and f in rec.flags
                t["expected_flags"] += 1
                t["flags_caught"] += hit
                doc["expected_flags"] += 1
                doc["flags_caught"] += hit
                by_type.setdefault(f, [0, 0])
                by_type[f][0] += 1
                by_type[f][1] += hit
            if rec is None:
                continue
            t["found_assets"] += 1
            doc["found"] += 1
            checks = [(getattr(rec, f) or "").lower() == str(a[f]).lower() for f in TEXT_FIELDS]
            checks += [_num_ok(getattr(rec, f), a[f], tol) for f, tol in NUMERIC_TOL.items()]
            n_ok = sum(checks)
            t["fields"] += len(checks)
            t["fields_correct"] += n_ok
            doc["fields"] += len(checks)
            doc["fields_correct"] += n_ok
            kind = "scanned" if scanned else "digital"
            t[f"fields_{kind}"] += len(checks)
            t[f"fields_{kind}_correct"] += n_ok
            if rec.status == "accepted":
                t["accepted_fields"] += len(checks)
                t["accepted_wrong"] += len(checks) - n_ok
            if not expected_flags and a["asset_name"] not in exp["review_assets"] and n_ok == len(checks):
                # a correct record from a clean document: sending it to review is a false flag
                t["clean_assets"] += 1
                t["false_flags"] += any(f in REVIEW_FLAGS for f in rec.flags)
            true_pt = places.get((a["city"].lower(), a["state"]))
            if true_pt and rec.lat is not None:
                d = haversine_km((rec.lat, rec.lon), (true_pt[0], true_pt[1]))
                geo_err.append(d)
                t["geocoded"] += 1
                t["geocode_within_250m"] += d <= 0.25

        for r in records:
            t["records"] += 1
            t["accepted"] += r.status == "accepted"
            t["extra_records"] += _norm(r.asset_name) not in truth_names
            for c in r.citations.values():
                t["citations"] += 1
                t["citations_verified"] += c.verified
        doc["field_accuracy"] = _ratio(doc["fields_correct"], doc["fields"])
        per_doc.append(doc)

    n_docs = len(per_doc) or 1
    return {
        "label": label,
        "extractor": cfg.provider or "heuristic",
        "config": {k: getattr(cfg, k) for k in ("citation_check", "resolve", "repair", "validate", "use_images")},
        "asset_recall": _ratio(t["found_assets"], t["truth_assets"]),
        "field_accuracy": _ratio(t["fields_correct"], t["fields"]),
        "field_accuracy_digital": _ratio(t["fields_digital_correct"], t["fields_digital"]),
        "field_accuracy_scanned": _ratio(t["fields_scanned_correct"], t["fields_scanned"]),
        "citation_validity": _ratio(t["citations_verified"], t["citations"]),
        "error_detection_recall": _ratio(t["flags_caught"], t["expected_flags"]),
        "false_flag_rate": _ratio(t["false_flags"], t["clean_assets"]),
        "straight_through_rate": _ratio(t["accepted"], t["records"]),
        "register_error_rate": _ratio(t["accepted_wrong"], t["accepted_fields"]),
        "geocode_accuracy_250m": _ratio(t["geocode_within_250m"], t["geocoded"]),
        "median_geocode_error_km": round(statistics.median(geo_err), 3) if geo_err else None,
        "seconds_per_doc": round(sum(seconds) / n_docs, 3),
        "tokens_per_doc": round((t["input_tokens"] + t["output_tokens"]) / n_docs),
        "cost_per_doc_usd": round(t["cost_usd"] / n_docs, 5),
        "errors_by_type": {k: {"expected": v[0], "caught": v[1]} for k, v in sorted(by_type.items())},
        "documents": len(per_doc),
        "totals": t,
        "per_document": per_doc,
    }


@contextmanager
def _env(**kv):
    old = {k: os.environ.get(k) for k in kv}
    os.environ.update({k: str(v) for k, v in kv.items()})
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def ablation_configs(provider: str) -> dict[str, AgentConfig]:
    base = AgentConfig(provider=provider)
    configs = {
        "agent (full)": base,
        "single call baseline": AgentConfig.baseline(provider),
        "no location search": base.but(resolve=False),
        "no citation check": base.but(citation_check=False),
    }
    if provider not in {"heuristic", None}:
        configs["no repair loop"] = base.but(repair=False)
    if provider not in {"heuristic", "mock", None}:
        configs["text only (no page images)"] = base.but(use_images=False)
    return configs


def run_ablations(corpus_dir: str | Path, provider: str = "heuristic") -> dict[str, dict]:
    return {name: evaluate(corpus_dir, config=cfg, label=name) for name, cfg in ablation_configs(provider).items()}


def run_guard(corpus_dir: str | Path, hallucination: float = 0.15) -> dict[str, dict]:
    """The citation guard under a simulated LLM that hallucinates numbers with fake quotes."""
    out = {}
    with _env(ASSETLENS_MOCK_HALLUCINATION=hallucination):
        for name, cfg in {"agent (full)": AgentConfig(provider="mock"),
                          "no repair loop": AgentConfig(provider="mock", repair=False),
                          "no citation check": AgentConfig(provider="mock", citation_check=False),
                          "single call baseline": AgentConfig.baseline("mock")}.items():
            out[name] = evaluate(corpus_dir, config=cfg, label=name)
    return out


# ------------------------------------------------------------------ reporting

def _pct(v) -> str:
    return "n/a" if v is None else f"{v:.1%}"


ROWS = [("Asset recall", "asset_recall"), ("Field accuracy", "field_accuracy"),
        ("Field accuracy, digital", "field_accuracy_digital"), ("Field accuracy, scanned", "field_accuracy_scanned"),
        ("Citation validity", "citation_validity"), ("Error detection recall", "error_detection_recall"),
        ("False flag rate", "false_flag_rate"), ("Straight through rate", "straight_through_rate"),
        ("Register error rate", "register_error_rate"), ("Geocode accuracy (250 m)", "geocode_accuracy_250m")]


def to_markdown(result: dict) -> str:
    """The headline table (kept compatible with v0)."""
    lines = ["| Metric | Value |", "| --- | --- |"]
    for label, key in ROWS[:1] + ROWS[1:2] + ROWS[4:8]:
        lines.append(f"| {label} | {_pct(result.get(key))} |")
    return "\n".join(lines)


def full_report(result: dict, ablations: Optional[dict] = None, guard: Optional[dict] = None,
                title: str = "AssetLens evaluation", corpus: str = "corpus") -> str:
    t = result["totals"]
    out = [f"# {title}", "",
           f"Corpus `{corpus}`: {result['documents']} documents, {t['truth_assets']} assets. "
           f"Extractor `{result['extractor']}`. Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC.", "",
           "## Headline metrics", "", "| Metric | Value | Target |", "| --- | --- | --- |"]
    for label, key in ROWS:
        target = TARGETS.get(key)
        tgt = "" if target is None else (f"under {target:.0%}" if key == "false_flag_rate" else f"{target:.0%}")
        out.append(f"| {label} | {_pct(result.get(key))} | {tgt} |")
    out += [f"| Median geocode error | {result['median_geocode_error_km']} km | |",
            f"| Seconds per document | {result['seconds_per_doc']} | |",
            f"| Tokens per document | {result['tokens_per_doc']:,} | |",
            f"| Cost per document | ${result['cost_per_doc_usd']:.4f} | |", "",
            "## Injected errors", "", "| Error | Expected | Caught |", "| --- | --- | --- |"]
    for k, v in result["errors_by_type"].items():
        out.append(f"| {k} | {v['expected']} | {v['caught']} |")
    out += ["", "## By document", "",
            "| Document | Layout | Scanned | Assets found | Field accuracy | Errors caught | In review | Seconds |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for d in result["per_document"]:
        out.append(f"| {d['doc_id']} | {d['layout']} ({d['file_type']}) | {'yes' if d['scanned'] else 'no'} | "
                   f"{d['found']}/{d['truth']} | {_pct(d['field_accuracy'])} | {d['flags_caught']}/{d['expected_flags']} "
                   f"| {d['in_review']} | {d['seconds']} |")
    keys = [("Recall", "asset_recall"), ("Field acc.", "field_accuracy"), ("Error recall", "error_detection_recall"),
            ("False flags", "false_flag_rate"), ("Straight through", "straight_through_rate"),
            ("Register errors", "register_error_rate")]
    for heading, runs, note in (
            ("Baseline and ablations", ablations,
             "The single call baseline is one extraction pass with no location search, no quote check, no repair "
             "and no validation; geocoding still runs, so city misspellings are still corrected."),
            ("Citation guard under simulated hallucination", guard,
             "A simulated LLM (provider `mock`) returns the true values but corrupts about 15% of records: one "
             "number changed and backed by an invented quote. This isolates what the citation check and the repair "
             "loop do; it is a simulation, not a model benchmark.")):
        if not runs:
            continue
        out += ["", f"## {heading}", "", note, "", "| Run | " + " | ".join(k for k, _ in keys) + " |",
                "| --- |" + " --- |" * len(keys)]
        for name, r in runs.items():
            out.append(f"| {name} | " + " | ".join(_pct(r.get(k)) for _, k in keys) + " |")
    out += ["", "## Notes", "",
            "* Synthetic street addresses are invented, so geocode accuracy measures placement in the right city "
            "(the offline geocoder uses city centroids). Street level accuracy needs real addresses and "
            "`ASSETLENS_ONLINE_GEOCODE=1`.",
            "* The offline extractor was written with these layouts in view, so its scores are an upper bound for "
            "layouts it knows. Run with `--llm <provider>` to score a model, and add new layouts to test transfer.",
            "* Register error rate counts wrong fields in records the agent accepted without review: the errors a "
            "user of the register would actually see."]
    return "\n".join(out) + "\n"
