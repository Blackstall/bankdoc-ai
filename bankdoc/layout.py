"""Positional text: words with coordinates grouped into lines and segments.

Both engines produce this representation, from the PDF text layer (pdfplumber) or from OCR (RapidOCR) on pages that
are images. A *segment* is a run of words on one line separated by small gaps, typically one table cell or one
label/value. Coordinates are PDF points (1/72 inch) from the top-left of the page.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    text: str
    x0: float
    x1: float
    conf: float = 1.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    page: int
    top: float
    bottom: float
    segments: list[Segment] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "  ".join(s.text for s in self.segments)

    @property
    def conf(self) -> float:
        return min((s.conf for s in self.segments), default=1.0)


@dataclass
class RawTable:
    page: int
    columns: list[str]
    rows: list[list[str]]
    source: str  # "docling" | "pdfplumber"


@dataclass
class ParsedDocument:
    engine: str
    pages: int
    ocr_pages: list[int]
    lines: list[Line]
    tables: list[RawTable] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)  # paragraphs from the engine (docling), for display/search
    timings_ms: dict[str, float] = field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def group_lines(boxes: list[tuple[float, float, float, float, str, float]], page: int, gap: float = 7.0) -> list[Line]:
    """boxes: (x0, top, x1, bottom, text, conf). Groups boxes into lines by vertical overlap, then into segments by
    horizontal gap."""
    boxes = sorted(boxes, key=lambda b: ((b[1] + b[3]) / 2, b[0]))
    lines: list[list] = []
    for b in boxes:
        cy, h = (b[1] + b[3]) / 2, max(b[3] - b[1], 1)
        for ln in lines:
            lcy, lh = ln[0], ln[1]
            if abs(cy - lcy) <= 0.5 * min(h, lh) + 0.5:
                ln[2].append(b)
                break
        else:
            lines.append([cy, h, [b]])
    out = []
    for _, _, bs in sorted(lines, key=lambda x: x[0]):
        bs.sort(key=lambda b: b[0])
        segs: list[Segment] = []
        for x0, _t, x1, _b, text, conf in bs:
            if segs and x0 - segs[-1].x1 <= gap:
                s = segs[-1]
                s.text, s.x1, s.conf = f"{s.text} {text}", x1, min(s.conf, conf)
            else:
                segs.append(Segment(text, x0, x1, conf))
        out.append(Line(page, min(b[1] for b in bs), max(b[3] for b in bs), segs))
    return out
