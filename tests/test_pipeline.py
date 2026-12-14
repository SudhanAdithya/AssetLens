"""End to end behaviour of the agent on the core corpus and the injected errors."""
from pathlib import Path

import pytest

from assetlens.agent import AgentConfig
from assetlens.citations import match_score, quote_on_page
from assetlens.pipeline import process

FIXTURE = Path(__file__).parent / "fixtures" / "kbs_reit_iii_schedule_iii_excerpt.txt"


def test_table_report_flags_total_mismatch(corpus):
    summary, records, _ = process(corpus / "harborline_2026q2.pdf")
    assert len(records) == 12
    assert "total_mismatch" in summary.flags
    assert all(r.citations["value_usd"].verified for r in records)
    assert all(r.county_fips for r in records)


def test_agent_resolves_one_vague_location_and_routes_the_other(corpus):
    _, records, trace = process(corpus / "cedar_ridge_2026q2.pdf")
    resolved = [r for r in records if "resolved_from_other_page" in r.flags]
    review = [r for r in records if r.status == "review"]
    assert len(resolved) == 1 and resolved[0].city == "Phoenix"
    assert len(review) == 1 and "vague_location" in review[0].flags
    assert review[0].geocode_method == "metro_centroid" and review[0].location_radius_km >= 40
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
    page = "Keystone Distribution Park Industrial 3840 Commerce Street Houston TX $48,400,000"
    assert quote_on_page("3840 Commerce Street", page)
    assert not quote_on_page("9999 Imaginary Lane", page)
    # numbers must match exactly: a fuzzy match would accept a hallucinated figure
    assert not quote_on_page("$48,900,000", page)
    assert match_score("3840  commerce   STREET", page) == 1.0


def test_trace_records_each_step(corpus):
    _, _, trace = process(corpus / "harborline_2026q2.pdf")
    steps = [t["step"] for t in trace]
    for step in ("parse", "classify", "extract", "verify", "geocode", "done"):
        assert step in steps


def test_langgraph_and_builtin_executors_agree(corpus):
    pytest.importorskip("langgraph")
    a = process(corpus / "cedar_ridge_2026q2.pdf", config=AgentConfig(orchestrator="builtin"))[1]
    b = process(corpus / "cedar_ridge_2026q2.pdf", config=AgentConfig(orchestrator="langgraph"))[1]
    assert [r.model_dump() for r in a] == [r.model_dump() for r in b]


def test_baseline_accepts_everything_and_skips_checks(corpus):
    summary, records, trace = process(corpus / "cedar_ridge_2026q2.pdf", config=AgentConfig.baseline())
    assert all(r.status == "accepted" for r in records)
    assert not any("resolved_from_other_page" in r.flags for r in records)
    assert "resolve" not in [t["step"] for t in trace]


def test_simulated_hallucinations_are_caught_and_repaired(corpus, monkeypatch):
    monkeypatch.setenv("ASSETLENS_MOCK_HALLUCINATION", "0.4")
    truth = {r.asset_name: r for r in process(corpus / "harborline_2026q2.pdf")[1]}

    _, guarded, trace = process(corpus / "harborline_2026q2.pdf", config=AgentConfig(provider="mock"))
    repaired = [r for r in guarded if "repaired_citation" in r.flags]
    assert repaired, "the mock should have corrupted some records"
    assert any(t["step"] == "repair" for t in trace)
    for r in guarded:
        t = truth[r.asset_name]
        assert (r.value_usd, r.size_sqft, r.ownership_pct) == (t.value_usd, t.size_sqft, t.ownership_pct)

    _, unrepaired, _ = process(corpus / "harborline_2026q2.pdf", config=AgentConfig(provider="mock", repair=False))
    held = [r for r in unrepaired if r.status == "review"]
    assert held and all("citation_unverified" in r.flags for r in held)

    _, unguarded, _ = process(corpus / "harborline_2026q2.pdf",
                              config=AgentConfig(provider="mock", citation_check=False))
    wrong = [r for r in unguarded if r.value_usd != truth[r.asset_name].value_usd
             or r.size_sqft != truth[r.asset_name].size_sqft
             or r.ownership_pct != truth[r.asset_name].ownership_pct]
    assert wrong and all(r.status == "accepted" for r in wrong)


def test_llm_failure_falls_back_to_offline_extractor(corpus, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    summary, records, trace = process(corpus / "harborline_2026q2.pdf", provider="anthropic")
    assert "llm_fallback" in summary.flags and len(records) == 12
    assert any("offline extractor" in t["detail"] for t in trace)
