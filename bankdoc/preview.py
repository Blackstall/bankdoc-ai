"""Page images for the document preview."""

from __future__ import annotations

import io
from functools import lru_cache

import pypdfium2 as pdfium


@lru_cache(maxsize=64)
def render_page(pdf: bytes, page: int = 0, width: int = 900) -> bytes:
    doc = pdfium.PdfDocument(pdf)
    if not 0 <= page < len(doc):
        raise IndexError(page)
    p = doc[page]
    img = p.render(scale=width / p.get_width()).to_pil()
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def page_count(pdf: bytes) -> int:
    return len(pdfium.PdfDocument(pdf))
