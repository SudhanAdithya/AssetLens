"""LLM extractor using any OpenAI compatible chat endpoint.

Free options that work with this client:
  * gemini     Google AI Studio free tier      (GEMINI_API_KEY)
  * groq       Groq free tier                  (GROQ_API_KEY)
  * openrouter OpenRouter free models          (OPENROUTER_API_KEY)
  * ollama     local models, no key needed     (ollama serve)

Model names change often; override with ASSETLENS_LLM_MODEL if a default
stops working.
"""
from __future__ import annotations

import json
import os
import re

import requests

from ..schema import AssetRecord, Citation, DocumentSummary, ParsedDocument
from .heuristic import extract_summary, normalize_type

PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "gemini-2.5-flash"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "meta-llama/llama-3.3-70b-instruct:free"),
    "ollama": ("http://localhost:11434/v1", None, "llama3.1"),
}

SYSTEM = (
    "You extract real estate assets from private fund documents. Return only JSON, no prose. "
    "Never invent values. Every value must come with the exact text it was read from."
)

INSTRUCTIONS = """Extract every real estate property listed in the pages below.
Return JSON of the form:
{"assets": [{
  "asset_name": str,
  "asset_type": "office|industrial|multifamily|retail|hotel|other",
  "address": str or null, "city": str or null, "state": two letter code or null,
  "location_precision": "street|city|metro|state|unknown",
  "size_sqft": number or null,
  "value_usd": number in full US dollars or null,
  "ownership_pct": number from 0 to 100 or null,
  "quotes": {"<field name>": {"page": int, "quote": "exact text copied from that page"}}
}]}
Include a quote for asset_name and for every non null field. Convert "$43.5 million" to 43500000.
If a location is only described as a metro area, set location_precision to "metro".

PAGES:
"""


def _relevant_pages(doc: ParsedDocument, max_chars: int = 24000) -> str:
    chunks, size = [], 0
    for p in doc.pages:
        if not re.search(r"\$|%|square f|sq ?ft|sf\b", p.text, re.I):
            continue
        block = f"\n--- page {p.number} ---\n{p.text}"
        if size + len(block) > max_chars:
            break
        chunks.append(block)
        size += len(block)
    return "".join(chunks)


def _parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def call_llm(prompt: str, provider: str) -> str:
    base, key_env, default_model = PROVIDERS[provider]
    headers = {"Content-Type": "application/json"}
    if key_env:
        key = os.getenv(key_env)
        if not key:
            raise RuntimeError(f"{key_env} is not set")
        headers["Authorization"] = f"Bearer {key}"
    body = {
        "model": os.getenv("ASSETLENS_LLM_MODEL", default_model),
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
    }
    r = requests.post(f"{base}/chat/completions", headers=headers, json=body, timeout=120)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def extract(doc: ParsedDocument, provider: str) -> tuple[DocumentSummary, list[AssetRecord]]:
    summary = extract_summary(doc)
    raw = call_llm(INSTRUCTIONS + _relevant_pages(doc), provider)
    data = _parse_json(raw)
    records = []
    for a in data.get("assets", []):
        if not a.get("asset_name"):
            continue
        rec = AssetRecord(
            doc_id=doc.doc_id,
            fund_name=summary.fund_name,
            report_date=summary.report_date,
            asset_name=str(a["asset_name"]).strip(),
            asset_type=normalize_type(a.get("asset_type")),
            address=a.get("address"),
            city=a.get("city"),
            state=(a.get("state") or None),
            location_precision=a.get("location_precision") or "unknown",
            size_sqft=a.get("size_sqft"),
            value_usd=a.get("value_usd"),
            ownership_pct=a.get("ownership_pct"),
        )
        for field, q in (a.get("quotes") or {}).items():
            if isinstance(q, dict) and q.get("quote"):
                rec.citations[field] = Citation(page=int(q.get("page") or 1), quote=str(q["quote"]))
        records.append(rec)
    summary.doc_type = "llm"
    summary.extractor = f"llm:{provider}"
    return summary, records
