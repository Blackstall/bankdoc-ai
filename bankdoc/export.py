"""JSON, CSV and Excel exports of an extraction result."""

from __future__ import annotations

import csv
import io
import json
import zipfile

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from bankdoc import config
from bankdoc.pipeline import clean_tables
from bankdoc.schemas import DOC_LABELS, FIELD_SPECS, TABLE_SPECS, ExtractionResult

STATUS_FILL = {"review": "FFF2CC", "missing": "F8CBAD", "corrected": "DDEBF7"}


def to_dict(result: ExtractionResult, corrections: list[dict] | None = None) -> dict:
    """Clean, consumer-facing JSON: values with their status, tables, checks, provenance."""
    dtype = result.classification.doc_type
    return {
        "document": {"doc_id": result.doc_id, "filename": result.filename, "type": dtype, "type_label": DOC_LABELS.get(dtype, dtype),
                     "classification_confidence": result.classification.confidence, "pages": result.pages, "ocr_pages": result.ocr_pages,
                     "engine": result.engine, "needs_review": result.needs_review},
        "fields": {k: {"value": f.value, "status": f.status, "confidence": f.confidence, "source": f.source, "note": f.note}
                   for k, f in result.fields.items()},
        "tables": clean_tables(result.tables),
        "validation": [c.model_dump() for c in result.validation],
        "warnings": result.warnings,
        "llm_assist": result.assist or None,
        "corrections": corrections or [],
        "disclaimer": config.DISCLAIMER,
    }


def to_json(result: ExtractionResult, corrections: list[dict] | None = None) -> bytes:
    return json.dumps(to_dict(result, corrections), indent=2, default=str).encode("utf-8")


def _csv(rows: list[list]) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue()


def fields_csv(result: ExtractionResult) -> str:
    specs = FIELD_SPECS.get(result.classification.doc_type, {})
    rows = [["field", "label", "value", "status", "confidence", "source"]]
    for k, f in result.fields.items():
        rows.append([k, specs.get(k, ("", "", k))[2], "" if f.value is None else f.value, f.status, f.confidence, f.source])
    return _csv(rows)


def table_csv(result: ExtractionResult, table: str) -> str:
    cols = TABLE_SPECS.get(result.classification.doc_type, {}).get(table, [])
    rows = clean_tables(result.tables).get(table, [])
    return _csv([cols] + [["" if r.get(c) is None else r.get(c) for c in cols] for r in rows])


def to_csv_zip(result: ExtractionResult) -> bytes:
    """fields.csv plus one CSV per table, zipped (a single CSV cannot hold both shapes)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("fields.csv", fields_csv(result))
        for t in TABLE_SPECS.get(result.classification.doc_type, {}):
            z.writestr(f"{t}.csv", table_csv(result, t))
        z.writestr("validation.csv", _csv([["check", "status", "message"]] + [[c.id, c.status, c.message] for c in result.validation]))
        z.writestr("README.txt", config.DISCLAIMER + "\n")
    return buf.getvalue()


def to_xlsx(result: ExtractionResult, corrections: list[dict] | None = None) -> bytes:
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="1F3A5F")

    def sheet(ws, header, rows, status_col=None):
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), head_fill
        for r in rows:
            ws.append(r)
            if status_col is not None and (fill := STATUS_FILL.get(str(r[status_col]))):
                for c in ws[ws.max_row]:
                    c.fill = PatternFill("solid", fgColor=fill)
        for i, col in enumerate(ws.columns, 1):
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[get_column_letter(i)].width = min(60, max(10, width + 2))
        ws.freeze_panes = "A2"

    dtype = result.classification.doc_type
    specs = FIELD_SPECS.get(dtype, {})
    ws = wb.active
    ws.title = "Fields"
    sheet(ws, ["Field", "Label", "Value", "Status", "Confidence", "Source"],
          [[k, specs.get(k, ("", "", k))[2], f.value, f.status, f.confidence, f.source] for k, f in result.fields.items()], status_col=3)
    for t, cols in TABLE_SPECS.get(dtype, {}).items():
        rows = clean_tables(result.tables).get(t, [])
        sheet(wb.create_sheet(t[:31].title()), cols, [[r.get(c) for c in cols] for r in rows])
    sheet(wb.create_sheet("Validation"), ["Check", "Status", "Message", "Fields"],
          [[c.id, c.status, c.message, ", ".join(c.fields)] for c in result.validation])
    if corrections:
        sheet(wb.create_sheet("Corrections"), ["When", "Reviewer", "Target", "Old", "New", "Note"],
              [[c["at"], c["reviewer"], c["target"], json.dumps(c["old_value"]), json.dumps(c["new_value"]), c.get("note") or ""] for c in corrections])
    about = wb.create_sheet("About")
    for row in (["Document", result.filename], ["Type", DOC_LABELS.get(dtype, dtype)], ["Engine", result.engine],
                ["Pages", result.pages], ["Pages read with OCR", result.ocr_pages], ["Needs review", result.needs_review],
                ["Disclaimer", config.DISCLAIMER]):
        about.append(row)
        about.cell(about.max_row, 1).font = bold
    about.column_dimensions["A"].width = 22
    about.column_dimensions["B"].width = 100
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
