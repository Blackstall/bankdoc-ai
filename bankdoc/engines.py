"""Document engines: turn a PDF into a ParsedDocument.

* ``LiteEngine``: positional text from the PDF text layer (pdfplumber); pages without a text layer are rendered and
  read with RapidOCR (ONNX). Ruled tables are read with pdfplumber. Small enough for a free-tier container.
* ``DoclingEngine``: everything above, plus Docling's layout analysis and TableFormer table structure, with Docling's
  own OCR on image pages. Needs PyTorch and model downloads (about 1-2 GB).

Both share the positional lines, so extraction code is the same and the difference in results comes from the tables.
"""

from __future__ import annotations

import io
import logging
import os
import time
from functools import lru_cache

import pdfplumber
import pypdfium2 as pdfium

from bankdoc import config
from bankdoc.layout import Line, ParsedDocument, RawTable, group_lines

log = logging.getLogger("bankdoc.engines")
OCR_SCALE = 2.4  # render scale for OCR (about 170 dpi)


class DocumentError(ValueError):
    pass


def check_pdf(data: bytes) -> int:
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise DocumentError(f"File is larger than {config.MAX_UPLOAD_MB} MB")
    if not data.startswith(b"%PDF"):
        raise DocumentError("Not a PDF file")
    try:
        n = len(pdfium.PdfDocument(data))
    except Exception as e:  # noqa: BLE001 - pdfium raises its own error types
        raise DocumentError(f"PDF could not be opened: {e}") from e
    if n > config.MAX_PAGES:
        raise DocumentError(f"PDF has {n} pages; the limit is {config.MAX_PAGES}")
    return n


@lru_cache(maxsize=1)
def _ocr():
    from rapidocr import RapidOCR

    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    # Cap the detector's input size: on a full page at OCR_SCALE the default (no cap) peaks near 430 MB, which
    # with the UI process exceeds a 512 MB container. 0 = RapidOCR default.
    cap = int(os.environ.get("BANKDOC_OCR_DET_MAX", "0"))
    params = {"Det.limit_type": "max", "Det.limit_side_len": cap} if cap else {}
    # ONNX Runtime defaults to one thread per visible host core. Under a fractional CPU quota (free Render
    # instance) those threads mostly wait on the throttle, so the image pins this to 1. 0 = default.
    threads = int(os.environ.get("BANKDOC_OCR_THREADS", "0"))
    if threads:
        params |= {"EngineConfig.onnxruntime.intra_op_num_threads": threads,
                   "EngineConfig.onnxruntime.inter_op_num_threads": 1}
    return RapidOCR(params=params or None)


def estimate_skew(img) -> float:
    """Angle in degrees that straightens the text: the rotation whose horizontal projection profile is sharpest
    (text rows line up with pixel rows)."""
    import numpy as np
    from PIL import Image

    small = img.convert("L").resize((500, int(500 * img.height / img.width)))
    ink = small.point(lambda v: 255 if v < 160 else 0)
    best, best_score = 0.0, -1.0
    for a in np.arange(-2.0, 2.01, 0.1):
        prof = np.asarray(ink.rotate(float(a), resample=Image.NEAREST, fillcolor=0), dtype=np.float32).sum(axis=1)
        score = float(np.square(np.diff(prof)).sum())
        if score > best_score:
            best, best_score = float(a), score
    return best


def ocr_page(page: pdfium.PdfPage, page_no: int) -> list[Line]:
    from PIL import Image

    img = page.render(scale=OCR_SCALE).to_pil().convert("RGB")
    angle = estimate_skew(img)
    if abs(angle) >= 0.15:  # deskew: a slightly rotated scan otherwise splits table rows across lines
        img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    res = _ocr()(img)
    if res.boxes is None:
        return []
    boxes = []
    for box, txt, score in zip(res.boxes, res.txts, res.scores, strict=True):
        xs, ys = [p[0] / OCR_SCALE for p in box], [p[1] / OCR_SCALE for p in box]
        boxes.append((min(xs), min(ys), max(xs), max(ys), str(txt).strip(), float(score)))
    return group_lines([b for b in boxes if b[4]], page_no, gap=9.0)


def text_layer_lines(page: pdfplumber.page.Page, page_no: int) -> list[Line]:
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False, use_text_flow=False)
    return group_lines([(w["x0"], w["top"], w["x1"], w["bottom"], w["text"], 1.0) for w in words], page_no)


def ruled_tables(page: pdfplumber.page.Page, page_no: int) -> list[RawTable]:
    out = []
    for t in page.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"}):
        rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in t.extract()]
        if len(rows) >= 2 and len(rows[0]) >= 2:
            out.append(RawTable(page_no, rows[0], rows[1:], "pdfplumber"))
    return out


class LiteEngine:
    name = "lite"

    def parse(self, data: bytes) -> ParsedDocument:
        t0 = time.perf_counter()
        n = check_pdf(data)
        lines, tables, ocr_pages = [], [], []
        pdf = pdfium.PdfDocument(data)
        with pdfplumber.open(io.BytesIO(data)) as pl:
            for i in range(n):
                if pdf[i].get_textpage().count_chars() > 20:
                    lines += text_layer_lines(pl.pages[i], i + 1)
                    tables += ruled_tables(pl.pages[i], i + 1)
                else:
                    ocr_pages.append(i + 1)
                    lines += ocr_page(pdf[i], i + 1)
        return ParsedDocument(self.name, n, ocr_pages, lines, tables, timings_ms={"parse": (time.perf_counter() - t0) * 1000})


class DoclingEngine(LiteEngine):
    name = "docling"

    @staticmethod
    @lru_cache(maxsize=1)
    def _converter():
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        opts = PdfPipelineOptions(do_ocr=True, do_table_structure=True, ocr_options=RapidOcrOptions())
        opts.table_structure_options.do_cell_matching = True
        return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})

    def parse(self, data: bytes) -> ParsedDocument:
        from docling.datamodel.base_models import DocumentStream

        base = super().parse(data)
        t0 = time.perf_counter()
        res = self._converter().convert(DocumentStream(name="upload.pdf", stream=io.BytesIO(data)))
        doc = res.document
        tables, texts = [], []
        for item, _lvl in doc.iterate_items():
            if type(item).__name__ == "TableItem":
                df = item.export_to_dataframe(doc=doc)
                cols = [str(c) for c in df.columns]
                rows = [[("" if v is None else str(v)).strip() for v in r] for r in df.itertuples(index=False)]
                if all(c.isdigit() for c in cols):  # no header detected: treat the first row as the header
                    cols, rows = (rows[0], rows[1:]) if rows else (cols, rows)
                tables.append(RawTable(item.prov[0].page_no if item.prov else 1, cols, rows, "docling"))
            elif getattr(item, "text", None):
                texts.append(item.text)
        base.engine, base.tables, base.texts = self.name, tables, texts
        base.timings_ms["docling"] = (time.perf_counter() - t0) * 1000
        return base


def docling_available() -> bool:
    try:
        import docling  # noqa: F401

        return True
    except ImportError:
        return False


@lru_cache(maxsize=2)
def get_engine(name: str | None = None) -> LiteEngine:
    name = (name or config.ENGINE).lower()
    if name == "auto":
        name = "docling" if docling_available() else "lite"
    if name == "docling":
        if not docling_available():
            raise RuntimeError("Docling is not installed; use BANKDOC_ENGINE=lite or install requirements-docling.txt")
        return DoclingEngine()
    return LiteEngine()
