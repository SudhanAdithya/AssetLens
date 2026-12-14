"""Turn a source document into pages of text plus detected tables.

Hybrid parsing, following the design doc:

1. Each PDF page is checked for a text layer. Digital pages go through
   pdfplumber (text with coordinates, ruled table detection). Pages with no
   usable text layer are treated as scanned: rendered with pypdfium2 and read
   with Tesseract OCR, and schedule tables are rebuilt from word positions.
2. A cheap classification pass labels each page (portfolio summary, property
   schedule, property narrative, address appendix, Schedule III, commentary)
   so the extractors and the LLM only look at pages that matter.
3. Tables that run over a page break are stitched before extraction so rows
   are neither lost nor duplicated.

HTML filings (SEC 10-Ks) have no pages, so their text is chunked into
pseudo pages for citations and their <table> elements become tables.
"""
from __future__ import annotations

import html
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from statistics import median
from typing import Optional

import pdfplumber

from .schema import Page, ParsedDocument, Word
from .tables import is_header, map_header, stitch_tables

log = logging.getLogger(__name__)

HTML_PAGE_CHARS = 6000  # HTML filings have no pages, so we chunk them for citations
MIN_TEXT_CHARS = 25  # below this a page is treated as scanned
OCR_DPI = 300


# ------------------------------------------------------------------ PDF, digital

def _parse_pdf(path: Path, ocr_lang: str = "eng") -> tuple[list[Page], list[str]]:
    pages: list[Page] = []
    notes: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for i, p in enumerate(pdf.pages, start=1):
            text = p.extract_text() or ""
            if len(text.strip()) >= MIN_TEXT_CHARS:
                try:
                    tables = p.extract_tables() or []
                except Exception:  # table detection is best effort
                    tables = []
                pages.append(Page(number=i, text=text, tables=tables, source="text",
                                  width=float(p.width), height=float(p.height)))
                continue
            page = ocr_page(path, i, float(p.width), float(p.height), lang=ocr_lang)
            pages.append(page)
            notes.append(f"page {i}: no text layer, read with OCR "
                         f"(mean confidence {page.ocr_confidence or 0:.0f})")
    return pages, notes


def pdf_words(path: str | Path, page_number: int) -> list[Word]:
    """Words with coordinates (PDF points, top-left origin) from a digital page."""
    with pdfplumber.open(str(path)) as pdf:
        p = pdf.pages[page_number - 1]
        return [Word(text=w["text"], x0=w["x0"], top=w["top"], x1=w["x1"], bottom=w["bottom"])
                for w in p.extract_words(keep_blank_chars=False, use_text_flow=True)]


# ------------------------------------------------------------------ PDF, scanned

def render_page_image(path: str | Path, page_number: int, dpi: int = 150):
    """Render one PDF page to a PIL image."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        page = pdf[page_number - 1]
        bitmap = page.render(scale=dpi / 72)
        img = bitmap.to_pil()
        page.close()
        return img
    finally:
        pdf.close()


def ocr_available() -> bool:
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def _runs(dark, length: int, axis: int, frac: float = 1.0):
    """Mask of pixels inside a straight run of `length` along `axis` that is at least `frac` dark."""
    import numpy as np

    d = dark if axis == 0 else dark.T
    h, w = d.shape
    if h < length:
        return np.zeros_like(dark)
    c = np.zeros((h + 1, w), dtype=np.int32)
    np.cumsum(d, axis=0, out=c[1:])
    full = (c[length:] - c[:-length]) >= int(frac * length)  # window starting at row i is dark enough
    starts = np.zeros((h + 1, w), dtype=np.int32)
    starts[: h - length + 1] += full
    starts[length: h + 1] -= full
    cover = np.cumsum(starts, axis=0)[:h] > 0
    return cover if axis == 0 else cover.T


def remove_rules(img, dpi: int = OCR_DPI):
    """Erase table grid lines, which otherwise turn into '|' and noise in OCR output."""
    import numpy as np
    from PIL import Image

    arr = np.asarray(img.convert("L")).copy()
    # Rules are thin grey strokes (about 140-190 after a scan) and darker than shaded fills
    # (200+), so a mid grey cut finds them; tolerate a few noisy pixels along each run.
    dark = arr < 196
    horiz = _runs(dark, int(dpi * 0.5), axis=1, frac=0.95)
    vert = _runs(dark, int(dpi * 0.2), axis=0, frac=0.95)
    # keep only thin strokes: a shaded header band is a long dark run too, but thick
    band = int(dpi * 0.035)
    lines = (horiz & ~_runs(horiz, band, axis=0)) | (vert & ~_runs(vert, band, axis=1))
    grown = lines.copy()
    grown[1:, :] |= lines[:-1, :]
    grown[:-1, :] |= lines[1:, :]
    grown[:, 1:] |= lines[:, :-1]
    grown[:, :-1] |= lines[:, 1:]
    arr[grown] = 255
    # levels: wash light fills (shaded header rows, paper tint) to white, keep glyph edges
    stretched = np.clip((arr.astype(np.float32) - 60.0) * (255.0 / 115.0), 0, 255).astype(np.uint8)
    return Image.fromarray(stretched)


def ocr_words(path: str | Path, page_number: int, lang: str = "eng") -> tuple[list[Word], list[list[Word]], float]:
    """OCR one page. Returns words in PDF points, words grouped by line, and mean confidence."""
    import pytesseract

    img = remove_rules(render_page_image(path, page_number, dpi=OCR_DPI))
    scale = 72 / OCR_DPI
    data = pytesseract.image_to_data(img, lang=lang, config="--psm 6",
                                     output_type=pytesseract.Output.DICT)
    words: list[Word] = []
    lines: dict[tuple, list[Word]] = {}
    confs = []
    for k in range(len(data["text"])):
        t = (data["text"][k] or "").strip()
        conf = float(data["conf"][k])
        if not t or conf < 0:
            continue
        w = Word(text=t, x0=data["left"][k] * scale, top=data["top"][k] * scale,
                 x1=(data["left"][k] + data["width"][k]) * scale,
                 bottom=(data["top"][k] + data["height"][k]) * scale)
        words.append(w)
        confs.append(conf)
        key = (data["block_num"][k], data["par_num"][k], data["line_num"][k])
        lines.setdefault(key, []).append(w)
    ordered = sorted(lines.values(), key=lambda ws: (median(x.top for x in ws), ws[0].x0))
    return words, [sorted(ws, key=lambda w: w.x0) for ws in ordered], (sum(confs) / len(confs) if confs else 0.0)


def ocr_page(path: Path, number: int, width: float, height: float, lang: str = "eng") -> Page:
    if not ocr_available():
        log.warning("page %s of %s is scanned but Tesseract is not installed", number, path.name)
        return Page(number=number, text="", source="ocr_unavailable", width=width, height=height,
                    ocr_confidence=0.0)
    _, lines, conf = ocr_words(path, number, lang)
    text = "\n".join(" ".join(w.text for w in line) for line in lines)
    tables = ocr_tables(lines)
    return Page(number=number, text=text, tables=tables, source="ocr", width=width, height=height,
                ocr_confidence=round(conf, 1))


def _cells(line: list[Word], gap: float) -> list[tuple[float, float, str]]:
    """Split one OCR line into cells wherever the horizontal gap is wide."""
    cells: list[list[Word]] = []
    for w in line:
        if cells and w.x0 - cells[-1][-1].x1 <= gap:
            cells[-1].append(w)
        else:
            cells.append([w])
    return [(c[0].x0, c[-1].x1, " ".join(w.text for w in c)) for c in cells]


def _clean_cell(text: str) -> Optional[str]:
    """Drop OCR debris that clings to cell edges (rule fragments, stray underscores)."""
    text = re.sub(r"^[\s|_\-—~«»'\"`.,]+|[\s|_\-—~«»'\"`,]+$", "", text)
    return text or None


def ocr_tables(lines: list[list[Word]]) -> list[list[list[Optional[str]]]]:
    """Rebuild schedule tables from OCR word positions.

    The header row is the line whose cells map to at least four known schedule
    columns. Its cell positions become column anchors, and each following line
    is cut into the same columns until the row rhythm breaks (a paragraph or a
    totals line after the table).
    """
    if not lines:
        return []
    heights = [w.bottom - w.top for line in lines for w in line] or [8.0]
    h = median(heights)
    gap = max(4.0, 0.75 * h)
    tables = []
    i = 0
    while i < len(lines):
        cells = _cells(lines[i], gap)
        header = [c[2] for c in cells]
        if not is_header(header, fuzzy=True):
            i += 1
            continue
        anchors = [c[0] for c in cells]
        value_col = map_header(header, fuzzy=True).get("value_usd")
        rows: list[list[Optional[str]]] = [header]
        prev_top = median(w.top for w in lines[i])
        pitch = None
        j = i + 1
        while j < len(lines):
            line = lines[j]
            top = median(w.top for w in line)
            step = top - prev_top
            if pitch is not None and step > 2.2 * pitch:
                break
            row: list[list[str]] = [[] for _ in anchors]
            for w in line:
                col = 0
                for k, a in enumerate(anchors):
                    if w.x0 >= a - 0.8 * h:
                        col = k
                row[col].append(w.text)
            values = [_clean_cell(" ".join(c)) if c else None for c in row]
            filled = sum(1 for v in values if v)
            first = (values[0] or "").lower()
            if filled < max(3, int(0.6 * len(anchors))) or first.startswith("total"):
                break
            if value_col is not None and not re.search(r"\d", values[value_col] or ""):
                break  # a footnote or paragraph under the table, not a data row
            rows.append(values)
            pitch = step if pitch is None else min(pitch, step) if step > 0 else pitch
            prev_top = top
            j += 1
        if len(rows) > 1:
            tables.append(rows)
        i = j
    return tables


# ------------------------------------------------------------------ HTML

class _HTMLBlocks(HTMLParser):
    """Collect text lines and tables from an HTML filing, in reading order."""

    BLOCK = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "table", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, object]] = []
        self.buf: list[str] = []
        self.skip = 0
        self.table_stack: list[list[list[str]]] = []
        self.row: Optional[list[str]] = None
        self.cell: Optional[list[str]] = None

    def _flush_text(self):
        text = re.sub(r"[ \t\xa0]+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            self.blocks.append(("text", text))

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "title", "head"}:
            self.skip += 1
        elif tag == "table":
            self._flush_text()
            self.table_stack.append([])
        elif tag == "tr" and self.table_stack:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []
        elif tag in self.BLOCK and not self.table_stack:
            self._flush_text()

    def handle_endtag(self, tag):
        if tag in {"script", "style", "title", "head"}:
            self.skip = max(0, self.skip - 1)
        elif tag in {"td", "th"} and self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell).replace("\xa0", " ")).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None and self.table_stack:
            if any(c for c in self.row):
                self.table_stack[-1].append(self.row)
            self.row = None
        elif tag == "table" and self.table_stack:
            rows = self.table_stack.pop()
            if rows:
                self.blocks.append(("table", rows))
        elif tag in self.BLOCK and not self.table_stack:
            self._flush_text()

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif not self.table_stack:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush_text()


def _row_text(row: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(c for c in row if c)).strip()


def _parse_html(raw: str) -> list[Page]:
    parser = _HTMLBlocks()
    parser.feed(raw)
    parser.close()
    pages: list[Page] = []
    lines: list[str] = []
    tables: list[list[list[Optional[str]]]] = []
    size = 0

    def flush():
        nonlocal lines, tables, size
        if lines or tables:
            pages.append(Page(number=len(pages) + 1, text="\n".join(lines), tables=tables, source="html"))
        lines, tables, size = [], [], 0

    for kind, payload in parser.blocks:
        if kind == "text":
            lines.append(payload)  # type: ignore[arg-type]
            size += len(payload) + 1  # type: ignore[arg-type]
            if size >= HTML_PAGE_CHARS:
                flush()
            continue
        rows: list[list[str]] = payload  # type: ignore[assignment]
        header = rows[0] if rows and is_header(rows[0]) else None
        chunk: list[list[Optional[str]]] = []
        for row in rows:
            text = _row_text(row)
            if size + len(text) > HTML_PAGE_CHARS and chunk:
                tables.append(chunk)
                flush()
                chunk = [list(header)] if header is not None else []
            chunk.append(list(row))
            lines.append(text)
            size += len(text) + 1
        if chunk:
            tables.append(chunk)
    flush()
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


# ------------------------------------------------------------------ classification

ADDRESS = re.compile(r"\d{2,6} [A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*, [A-Za-z .]+, [A-Z]{2}\b")


def classify_page(page: Page) -> str:
    """Cheap keyword pass that tags what a page is for."""
    t = page.text.lower()
    if "schedule iii" in t or "accumulated depreciation" in t:
        return "schedule_iii"
    if any(t and is_header(tb[0]) for tb in page.tables if tb):
        return "property_schedule"
    if re.search(r"schedule of (real estate )?investments|investment holdings|property schedule", t):
        return "property_schedule"
    if "square foot" in t and "interest" in t:
        return "property_narrative"
    if "appendix" in t and len(ADDRESS.findall(page.text)) >= 2:
        return "address_appendix"
    if "number of properties" in t or "total real estate value" in t or "portfolio summary" in t:
        return "portfolio_summary"
    if len(t) > 300:
        return "commentary"
    return "other"


RELEVANT_LABELS = {"property_schedule", "property_narrative", "address_appendix", "schedule_iii",
                   "portfolio_summary"}


# ------------------------------------------------------------------ entry point

def parse_document(path: str | Path, ocr_lang: str = "eng") -> ParsedDocument:
    doc, _ = parse_with_notes(path, ocr_lang)
    return doc


def parse_with_notes(path: str | Path, ocr_lang: str = "eng") -> tuple[ParsedDocument, list[str]]:
    path = Path(path)
    suffix = path.suffix.lower()
    notes: list[str] = []
    if suffix == ".pdf":
        pages, notes = _parse_pdf(path, ocr_lang)
        file_type = "pdf"
    elif suffix in {".htm", ".html"}:
        pages = _parse_html(path.read_text(errors="ignore"))
        file_type = "html"
    elif suffix == ".txt":
        pages = _chunk(path.read_text(errors="ignore"))
        file_type = "txt"
    else:
        raise ValueError(f"Unsupported file type: {suffix}")
    notes += stitch_tables(pages)
    for p in pages:
        p.label = classify_page(p)
    return ParsedDocument(doc_id=path.stem, source_path=str(path), pages=pages, file_type=file_type), notes


__all__ = ["parse_document", "parse_with_notes", "classify_page", "ocr_tables", "pdf_words", "ocr_words",
           "render_page_image", "ocr_available", "RELEVANT_LABELS", "map_header"]
