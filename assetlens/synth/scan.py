"""Turn a digital PDF into a realistic 'scanned' PDF with no text layer.

Pages are rasterised, converted to grey, rotated by a small random skew,
sprinkled with noise and JPEG compressed, then saved as an image-only PDF.
The parser must fall back to OCR to read them, which is what the scanned
variants in the extended benchmark are for.
"""
from __future__ import annotations

import io
import random
from pathlib import Path


def scan_pdf(src: str | Path, dest: str | Path, seed: int = 0, dpi: int = 200, max_skew_deg: float = 0.35,
             noise: float = 14.0, jpeg_quality: int = 55) -> Path:
    import pypdfium2 as pdfium
    from PIL import Image, ImageChops, ImageFilter

    rng = random.Random(seed)
    pdf = pdfium.PdfDocument(str(src))
    images = []
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            img = page.render(scale=dpi / 72).to_pil().convert("L")
            page.close()
            angle = rng.uniform(-max_skew_deg, max_skew_deg)
            img = img.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=255)
            grain = Image.effect_noise(img.size, noise).point(lambda v: 128 + (v - 128) * 0.6)
            img = ImageChops.add(img, grain, scale=1.0, offset=-128)
            img = img.filter(ImageFilter.GaussianBlur(radius=0.4))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=jpeg_quality)
            buf.seek(0)
            images.append(Image.open(buf).convert("RGB"))
    finally:
        pdf.close()
    dest = Path(dest)
    images[0].save(dest, format="PDF", save_all=True, append_images=images[1:], resolution=dpi)
    return dest
