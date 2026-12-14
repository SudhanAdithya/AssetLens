"""Page images and citation highlights for reviewers.

A reviewer approving a record should see the value on the page it came from.
For a PDF page we render a PNG and draw a box around the words that make up
the cited quote; the boxes are found from pdfplumber words on digital pages
and from OCR words on scanned ones. HTML and text documents have no page
image, so the API returns the page text with the quote's character span.
"""
from __future__ import annotations

import io
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from .schema import Word

RENDER_DPI = 110


def _tok(text: str) -> str:
    return re.sub(r"[^a-z0-9.%$]", "", text.lower())


def find_quote_boxes(words: list[Word], quote: str) -> list[tuple[float, float, float, float]]:
    """Return boxes (x0, top, x1, bottom) of the word run that best matches the quote."""
    q_tokens = [t for t in (_tok(w) for w in quote.split()) if t]
    if not q_tokens or not words:
        return []
    toks = [_tok(w.text) for w in words]
    n = len(q_tokens)
    target = "".join(q_tokens)
    best, best_i, best_len = 0.0, -1, n
    for size in {n, max(1, n - 1), n + 1}:
        for i in range(0, max(1, len(words) - size + 1)):
            cand = "".join(toks[i:i + size])
            if not cand:
                continue
            if cand == target:
                best, best_i, best_len = 1.0, i, size
                break
            if cand[:1] != target[:1] and size == n:
                continue
            r = SequenceMatcher(None, cand, target).ratio()
            if r > best:
                best, best_i, best_len = r, i, size
        if best == 1.0:
            break
    if best < 0.8 or best_i < 0:
        return []
    run = words[best_i:best_i + best_len]
    # merge words on the same line into one box
    boxes: list[list[float]] = []
    for w in run:
        if boxes and abs(boxes[-1][1] - w.top) < 3:
            b = boxes[-1]
            b[0], b[1], b[2], b[3] = min(b[0], w.x0), min(b[1], w.top), max(b[2], w.x1), max(b[3], w.bottom)
        else:
            boxes.append([w.x0, w.top, w.x1, w.bottom])
    return [tuple(b) for b in boxes]  # type: ignore[misc]


class PageRenderer:
    def __init__(self, cache_dir: str | Path = "var/pages"):
        self.cache = Path(cache_dir)

    def _dir(self, doc_id: str) -> Path:
        d = self.cache / re.sub(r"[^A-Za-z0-9_.-]", "_", doc_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def words(self, source_path: str, doc_id: str, page: int, scanned: bool) -> list[Word]:
        path = self._dir(doc_id) / f"{page}.words.json"
        if path.exists():
            return [Word(**w) for w in json.loads(path.read_text())]
        if scanned:
            from .parse import ocr_words

            words, _, _ = ocr_words(source_path, page)
        else:
            from .parse import pdf_words

            words = pdf_words(source_path, page)
        path.write_text(json.dumps([w.model_dump() for w in words]))
        return words

    def png(self, source_path: str, doc_id: str, page: int, quote: Optional[str] = None,
            scanned: bool = False, crop: bool = False) -> bytes:
        from PIL import ImageDraw

        from .parse import render_page_image

        base = self._dir(doc_id) / f"{page}.png"
        if base.exists():
            from PIL import Image

            img = Image.open(base).convert("RGB")
        else:
            img = render_page_image(source_path, page, dpi=RENDER_DPI).convert("RGB")
            img.save(base)
        boxes = []
        if quote:
            scale = RENDER_DPI / 72
            draw = ImageDraw.Draw(img, "RGBA")
            for x0, top, x1, bottom in find_quote_boxes(self.words(source_path, doc_id, page, scanned), quote):
                box = [x0 * scale - 3, top * scale - 2, x1 * scale + 3, bottom * scale + 2]
                boxes.append(box)
                draw.rectangle(box, fill=(255, 214, 0, 70), outline=(200, 120, 0, 255), width=2)
        if crop and boxes:
            # a window around the highlight, wide enough to show the row and its column header context
            x0 = min(b[0] for b in boxes)
            y0 = min(b[1] for b in boxes)
            x1 = max(b[2] for b in boxes)
            y1 = max(b[3] for b in boxes)
            w, h = img.size
            half_w = max(260, (x1 - x0) / 2 + 160)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            left = max(0, min(w - 2 * half_w, cx - half_w))
            top = max(0, cy - 170)
            img = img.crop((int(left), int(top), int(min(w, left + 2 * half_w)), int(min(h, top + 300))))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


def quote_span(text: str, quote: str) -> Optional[tuple[int, int]]:
    """Character span of a quote in page text (whitespace and case insensitive)."""
    if not quote:
        return None
    pattern = r"\s+".join(re.escape(part) for part in quote.split())
    m = re.search(pattern, text, flags=re.I)
    return (m.start(), m.end()) if m else None
