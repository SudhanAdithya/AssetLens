"""Turn a source document into pages of text plus detected tables."""
from __future__ import annotations

import html
import re
from pathlib import Path

import pdfplumber

from .schema import Page, ParsedDocument

HTML_PAGE_CHARS = 6000  # HTML filings have no pages, so we chunk them for citations


def _parse_pdf(path: Path) -> list[Page]:
    pages = []
    with pdfplumber.open(str(path)) as pdf:
        for i, p in enumerate(pdf.pages, start=1):
            text = p.extract_text() or ""
            try:
                tables = p.extract_tables() or []
            except Exception:  # table detection is best effort
                tables = []
            pages.append(Page(number=i, text=text, tables=tables))
    return pages


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</(tr|p|div|br|h\d|li)>", "\n", raw)
    raw = re.sub(r"(?i)</t[dh]>", " ", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(raw).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _chunk(text: str) -> list[Page]:
    pages, buf, n = [], [], 1
    size = 0
    for line in text.splitlines():
        buf.append(line)
        size += len(line) + 1
        if size >= HTML_PAGE_CHARS:
            pages.append(Page(number=n, text="\n".join(buf)))
            buf, size, n = [], 0, n + 1
    if buf:
        pages.append(Page(number=n, text="\n".join(buf)))
    return pages


def parse_document(path: str | Path) -> ParsedDocument:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pages = _parse_pdf(path)
    elif suffix in {".htm", ".html"}:
        pages = _chunk(_html_to_text(path.read_text(errors="ignore")))
    elif suffix == ".txt":
        pages = _chunk(path.read_text(errors="ignore"))
    else:
        raise ValueError(f"Unsupported file type: {suffix}")
    return ParsedDocument(doc_id=path.stem, source_path=str(path), pages=pages)
