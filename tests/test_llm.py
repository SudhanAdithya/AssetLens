"""LLM backends: request formats, image parts, JSON parsing, usage and cost, repair."""
import json
from pathlib import Path

import pytest

from assetlens.extract import llm
from assetlens.parse import parse_document
from assetlens.schema import Usage

REPLY = {"fund_name": "Harborline Industrial Partners II", "report_date": "2026-06-30",
         "stated_total_value_usd": None, "stated_asset_count": 12,
         "assets": [{"asset_name": "Keystone Distribution Park", "asset_type": "industrial",
                     "address": "3840 Commerce Street", "city": "Houston", "state": "Texas",
                     "location_precision": "street", "size_sqft": "186,000", "value_usd": 48400000,
                     "ownership_pct": 80,
                     "quotes": {"asset_name": {"page": 2, "quote": "Keystone Distribution Park"},
                                "value_usd": {"page": 2, "quote": "$48,400,000"}}}]}


class Recorder:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, url, headers, body, retries=2):
        self.calls.append((url, headers, body))
        return self.reply


def test_openai_compatible_request_with_page_images(corpus, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("ASSETLENS_LLM_PRICE_IN", "1.0")
    monkeypatch.setenv("ASSETLENS_LLM_PRICE_OUT", "4.0")
    rec = Recorder({"choices": [{"message": {"content": "```json\n" + json.dumps(REPLY) + "\n```"}}],
                    "usage": {"prompt_tokens": 2000, "completion_tokens": 500}})
    monkeypatch.setattr(llm, "_post", rec)
    doc = parse_document(corpus / "harborline_2026q2.pdf")
    summary, records = llm.extract(doc, "gemini")
    url, headers, body = rec.calls[0]
    assert url.endswith("/chat/completions") and headers["Authorization"] == "Bearer k"
    parts = body["messages"][1]["content"]
    assert any(p["type"] == "image_url" and p["image_url"]["url"].startswith("data:image/png;base64,") for p in parts)
    assert body["response_format"] == {"type": "json_object"}
    assert records[0].state == "TX" and records[0].size_sqft == 186000 and records[0].extractor == "llm:gemini"
    assert summary.usage.calls == 1 and summary.usage.images >= 1
    assert summary.usage.cost_usd == pytest.approx(2000 / 1e6 * 1.0 + 500 / 1e6 * 4.0)


def test_anthropic_request_format(corpus, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk")
    rec = Recorder({"content": [{"type": "text", "text": json.dumps(REPLY)}],
                    "usage": {"input_tokens": 3000, "output_tokens": 400}})
    monkeypatch.setattr(llm, "_post", rec)
    doc = parse_document(corpus / "harborline_2026q2.pdf")
    summary, records = llm.extract(doc, "anthropic", use_images=True)
    url, headers, body = rec.calls[0]
    assert url.endswith("/messages") and headers["x-api-key"] == "sk" and "anthropic-version" in headers
    content = body["messages"][0]["content"]
    assert any(p["type"] == "image" and p["source"]["media_type"] == "image/png" for p in content)
    assert body["system"] and summary.usage.input_tokens == 3000


def test_text_only_sends_no_images(corpus, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk")
    rec = Recorder({"content": [{"type": "text", "text": json.dumps(REPLY)}], "usage": {}})
    monkeypatch.setattr(llm, "_post", rec)
    llm.extract(parse_document(corpus / "harborline_2026q2.pdf"), "anthropic", use_images=False)
    assert all(p["type"] == "text" for p in rec.calls[0][2]["messages"][0]["content"])


def test_missing_key_and_unknown_provider_raise(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(llm.LLMError, match="OPENAI_API_KEY"):
        llm.call("openai", [{"type": "text", "text": "hi"}], Usage())
    doc = parse_document(Path(__file__).parent / "fixtures" / "kbs_reit_iii_schedule_iii_excerpt.txt")
    with pytest.raises(llm.LLMError, match="unknown LLM provider"):
        llm.extract(doc, "no-such-provider")


def test_parse_json_tolerates_fences_and_prose():
    assert llm.parse_json('Here you go:\n```json\n{"assets": []}\n```') == {"assets": []}
    with pytest.raises(llm.LLMError):
        llm.parse_json("no json here")


def test_page_selection_uses_classification(corpus):
    doc = parse_document(corpus / "cedar_ridge_2026q2.pdf")
    labels = [p.label for p in llm.select_pages(doc)]
    assert "property_narrative" in labels and "address_appendix" in labels
