"""Vision capable LLM extractor with pluggable backends.

Each relevant page is sent as a rendered image together with its text layer,
so the model can read layout the text layer loses (merged cells, columns)
while quoting exact text the citation check can verify. Backends:

  openai      OpenAI                          OPENAI_API_KEY
  anthropic   Anthropic Messages API          ANTHROPIC_API_KEY
  gemini      Google AI Studio (free tier)    GEMINI_API_KEY
  groq        Groq (free tier)                GROQ_API_KEY
  openrouter  OpenRouter (free models)        OPENROUTER_API_KEY
  ollama      local models, no key            (ollama serve)
  mock        deterministic simulated LLM for tests and guard ablations

Model names change often; set ASSETLENS_LLM_MODEL to override a default.
Token prices for the cost report come from ASSETLENS_LLM_PRICE_IN and
ASSETLENS_LLM_PRICE_OUT (USD per million tokens) and default to zero.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Optional

import requests

from ..parse import RELEVANT_LABELS
from ..schema import AssetRecord, Citation, DocumentSummary, ParsedDocument, Usage
from .heuristic import extract_summary, normalize_type, parse_number
from ..states import normalize_state

log = logging.getLogger(__name__)


@dataclass
class Provider:
    kind: str  # openai_compat | anthropic | mock
    base_url: str
    key_env: Optional[str]
    default_model: str
    vision: bool = True
    json_mode: bool = True


PROVIDERS: dict[str, Provider] = {
    "openai": Provider("openai_compat", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1-mini"),
    "anthropic": Provider("anthropic", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", "claude-sonnet-5-5",
                          json_mode=False),
    "gemini": Provider("openai_compat", "https://generativelanguage.googleapis.com/v1beta/openai",
                       "GEMINI_API_KEY", "gemini-2.5-flash"),
    "groq": Provider("openai_compat", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
                     "meta-llama/llama-4-scout-17b-16e-instruct"),
    "openrouter": Provider("openai_compat", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                           "meta-llama/llama-3.3-70b-instruct:free", vision=False, json_mode=False),
    "ollama": Provider("openai_compat", os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), None,
                       "llama3.2-vision", json_mode=False),
    "mock": Provider("mock", "", None, "mock-1"),
}

SYSTEM = (
    "You extract real estate assets from private fund documents into JSON. Never invent values. "
    "Every value must come with the exact text it was read from, copied character for character "
    "from the page text provided, and the page number it is on."
)

INSTRUCTIONS = """Extract every real estate property held by the fund in the pages below.
Return only JSON of this form:
{"fund_name": str or null,
 "report_date": "YYYY-MM-DD" or null,
 "stated_total_value_usd": number or null,
 "stated_asset_count": integer or null,
 "assets": [{
  "asset_name": str,
  "asset_type": "office|industrial|multifamily|retail|hotel|other",
  "address": str or null, "city": str or null, "state": two letter code or null, "zip": str or null,
  "location_precision": "street|city|metro|state|unknown",
  "size_sqft": number or null,
  "value_usd": number in full US dollars or null,
  "ownership_pct": number from 0 to 100 or null,
  "quotes": {"<field name>": {"page": int, "quote": "exact text copied from that page"}}
}]}
Rules:
- Include a quote for asset_name and for every non null field. Quotes must be short (the cell or phrase).
- Convert units: "$43.5 million" -> 43500000; a "($000s)" column -> multiply by 1000; "Value ($m)" -> millions.
- If a location is only described as a metro area, set city to the metro's main city and location_precision
  to "metro". If only a state is given, set location_precision to "state". Do not guess street addresses.
- Totals and subtotal rows are not assets.

PAGES:
"""

REPAIR = """The quotes below could not be found on the cited pages of the document.
For each item, find the exact text on the given page that supports the field, and return it with the value it
supports. If the page does not contain the field, return null for both.
Return only JSON: {"fixes": [{"asset_name": str, "field": str, "page": int, "quote": str or null,
"value": str or number or null}]}

ITEMS:
"""


class LLMError(RuntimeError):
    pass


def _price() -> tuple[float, float]:
    return float(os.getenv("ASSETLENS_LLM_PRICE_IN", "0")), float(os.getenv("ASSETLENS_LLM_PRICE_OUT", "0"))


def _page_png_b64(source_path: str, page: int, dpi: int = 110) -> str:
    from ..parse import render_page_image

    img = render_page_image(source_path, page, dpi=dpi).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def select_pages(doc: ParsedDocument, max_chars: int = 24000, max_pages: int = 8) -> list:
    """Page selection from the classification pass: schedules, narratives, appendices, summary."""
    pages = [p for p in doc.pages if p.label in RELEVANT_LABELS]
    if not pages:  # classifier found nothing: fall back to pages with numbers
        pages = [p for p in doc.pages if re.search(r"\$|%|square f|sq ?ft|sf\b", p.text, re.I)]
    out, size = [], 0
    for p in pages:
        if size + len(p.text) > max_chars or len(out) >= max_pages:
            break
        out.append(p)
        size += len(p.text)
    return out


def _messages(doc: ParsedDocument, pages: list, prompt: str, use_images: bool, provider: Provider) -> list:
    """Interleave page images and text layers in the provider's content format."""
    parts: list[dict] = [{"type": "text", "text": prompt}]
    for p in pages:
        if use_images and provider.vision and doc.file_type == "pdf":
            data = _page_png_b64(doc.source_path, p.number)
            if provider.kind == "anthropic":
                parts.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}})
            else:
                parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}})
        parts.append({"type": "text", "text": f"--- page {p.number} text layer ({p.label}) ---\n{p.text}"})
    return parts


def _post(url: str, headers: dict, body: dict, retries: int = 2) -> dict:
    for attempt in range(retries + 1):
        r = requests.post(url, headers=headers, json=body, timeout=180)
        if r.status_code in (429, 500, 502, 503, 529) and attempt < retries:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code >= 400:
            raise LLMError(f"{r.status_code} {r.text[:300]}")
        return r.json()
    raise LLMError("unreachable")


def call(provider_name: str, content: list[dict], usage: Usage, model: Optional[str] = None,
         max_tokens: int = 8000) -> str:
    """One chat call. Returns the text reply and adds token counts to `usage`."""
    prov = PROVIDERS[provider_name]
    model = model or os.getenv("ASSETLENS_LLM_MODEL") or prov.default_model
    key = None
    if prov.key_env:
        key = os.getenv(prov.key_env)
        if not key:
            raise LLMError(f"{prov.key_env} is not set")
    images = sum(1 for c in content if c["type"] in {"image", "image_url"})
    if prov.kind == "anthropic":
        data = _post(f"{prov.base_url}/messages",
                     {"x-api-key": key or "", "anthropic-version": "2023-06-01", "content-type": "application/json"},
                     {"model": model, "max_tokens": max_tokens, "temperature": 0, "system": SYSTEM,
                      "messages": [{"role": "user", "content": content}]})
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        u = data.get("usage", {})
        tin, tout = int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0))
    else:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        user_content: object = content if images else "\n\n".join(c["text"] for c in content)
        body = {"model": model, "temperature": 0, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_content}]}
        if prov.json_mode:
            body["response_format"] = {"type": "json_object"}
        data = _post(f"{prov.base_url}/chat/completions", headers, body)
        text = data["choices"][0]["message"]["content"] or ""
        u = data.get("usage") or {}
        tin, tout = int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
    pin, pout = _price()
    usage.calls += 1
    usage.input_tokens += tin
    usage.output_tokens += tout
    usage.images += images
    usage.cost_usd += tin / 1e6 * pin + tout / 1e6 * pout
    return text


def parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise LLMError("no JSON object in the reply")
    return json.loads(text[start:end + 1])


def _num(v) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return parse_number(str(v))


def records_from_json(data: dict, doc: ParsedDocument, summary: DocumentSummary, extractor: str) -> list[AssetRecord]:
    records = []
    for a in data.get("assets") or []:
        if not isinstance(a, dict) or not a.get("asset_name"):
            continue
        precision = (a.get("location_precision") or "unknown").lower()
        rec = AssetRecord(
            doc_id=doc.doc_id,
            fund_name=summary.fund_name,
            report_date=summary.report_date,
            asset_name=str(a["asset_name"]).strip(),
            asset_type=normalize_type(a.get("asset_type")),
            address=(a.get("address") or None),
            city=(a.get("city") or None),
            state=normalize_state(a.get("state")) if a.get("state") else None,
            zip=(str(a["zip"]) if a.get("zip") else None),
            location_precision=precision if precision in {"street", "city", "metro", "state", "unknown"} else "unknown",
            size_sqft=_num(a.get("size_sqft")),
            value_usd=_num(a.get("value_usd")),
            ownership_pct=_num(a.get("ownership_pct")),
            extractor=extractor,
        )
        for fld, q in (a.get("quotes") or {}).items():
            if isinstance(q, dict) and q.get("quote"):
                try:
                    page = int(q.get("page") or 1)
                except (TypeError, ValueError):
                    page = 1
                rec.citations[fld] = Citation(page=page, quote=str(q["quote"]))
        records.append(rec)
    return records


def extract(doc: ParsedDocument, provider: str, use_images: bool = True) -> tuple[DocumentSummary, list[AssetRecord]]:
    if provider == "mock":
        from .mock import extract as mock_extract

        return mock_extract(doc)
    if provider not in PROVIDERS:
        raise LLMError(f"unknown LLM provider {provider!r}; choose from {', '.join(PROVIDERS)}")
    summary = extract_summary(doc)  # regex summary first, the model can fill gaps
    pages = select_pages(doc)
    t0 = time.time()
    raw = call(provider, _messages(doc, pages, INSTRUCTIONS, use_images, PROVIDERS[provider]), summary.usage)
    data = parse_json(raw)
    summary.fund_name = summary.fund_name or data.get("fund_name")
    summary.report_date = summary.report_date or data.get("report_date")
    if summary.stated_total_value_usd is None:
        summary.stated_total_value_usd = _num(data.get("stated_total_value_usd"))
    if summary.stated_asset_count is None and data.get("stated_asset_count") is not None:
        try:
            summary.stated_asset_count = int(data["stated_asset_count"])
        except (TypeError, ValueError):
            pass
    summary.doc_type = "llm"
    summary.extractor = f"llm:{provider}"
    records = records_from_json(data, doc, summary, summary.extractor)
    log.info("%s: %d assets from %s in %.1fs", doc.doc_id, len(records), provider, time.time() - t0)
    return summary, records


def repair(doc: ParsedDocument, failures: list[tuple[AssetRecord, str]], provider: str,
           usage: Usage) -> list[dict]:
    """Ask the model to re-quote fields whose citations failed. Returns fixes."""
    if provider == "mock":
        from .mock import repair as mock_repair

        return mock_repair(doc, failures, usage)
    items = []
    pages_needed = set()
    for rec, fld in failures:
        cit = rec.citations.get(fld)
        page = cit.page if cit else 1
        pages_needed.add(page)
        items.append({"asset_name": rec.asset_name, "field": fld, "page": page,
                      "claimed_value": getattr(rec, fld, None), "claimed_quote": cit.quote if cit else None})
    pages = [p for p in doc.pages if p.number in pages_needed]
    prompt = REPAIR + json.dumps(items, indent=1)
    content = [{"type": "text", "text": prompt}] + [
        {"type": "text", "text": f"--- page {p.number} text layer ---\n{p.text}"} for p in pages]
    data = parse_json(call(provider, content, usage, max_tokens=3000))
    return [f for f in data.get("fixes") or [] if isinstance(f, dict)]
