"""BankDoc AI extraction and review API.

Run:  uvicorn api.main:app --port 8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from bankdoc import config, export, llm_map
from bankdoc.engines import DocumentError, docling_available
from bankdoc.pipeline import process
from bankdoc.preview import page_count, render_page
from bankdoc.schemas import DOC_LABELS, FIELD_SPECS, TABLE_SPECS
from bankdoc.store import CorrectionError, Store

log = logging.getLogger("bankdoc.api")
_h = logging.StreamHandler(sys.stdout)
_h.setFormatter(logging.Formatter("%(message)s"))
log.addHandler(_h)
log.setLevel(logging.INFO)
log.propagate = False

app = FastAPI(title="BankDoc AI", version=config.VERSION,
              description="Document extraction for synthetic banking documents. " + config.DISCLAIMER)
store = Store()
RESULTS_DIR = config.ROOT / "eval" / "results"


@app.middleware("http")
async def access_log(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    log.info(json.dumps({"path": request.url.path, "method": request.method, "status": response.status_code,
                         "ms": round((time.perf_counter() - t0) * 1000, 1)}))
    return response


def _doc_or_404(doc_id: int) -> dict:
    meta = store.get(doc_id)
    if meta is None:
        raise HTTPException(404, f"document {doc_id} not found")
    return meta


# ----------------------------------------------------------------------------- service


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": config.VERSION, "engine": config.ENGINE, "docling_installed": docling_available(),
            "llm": llm_map.describe(), "max_upload_mb": config.MAX_UPLOAD_MB, "max_pages": config.MAX_PAGES}


@app.get("/api/schema")
def schema() -> dict:
    """Document types, their fields (kind, required, label) and table columns."""
    return {t: {"label": DOC_LABELS[t], "fields": {k: {"kind": v[0], "required": v[1], "label": v[2]} for k, v in FIELD_SPECS[t].items()},
                "tables": TABLE_SPECS[t]} for t in FIELD_SPECS}


# ----------------------------------------------------------------------------- documents


@app.post("/api/documents", status_code=201)
def upload(file: UploadFile = File(...), engine: Literal["auto", "lite", "docling"] | None = Form(None),
           doc_type: str | None = Form(None)) -> dict:
    data = file.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if doc_type and doc_type not in FIELD_SPECS:
        raise HTTPException(422, f"unknown doc_type '{doc_type}'")
    try:
        result = process(data, file.filename or "upload.pdf", engine=engine, doc_type=doc_type)
    except DocumentError as e:
        raise HTTPException(422, str(e)) from e
    except RuntimeError as e:  # e.g. docling requested but not installed
        raise HTTPException(400, str(e)) from e
    doc_id = store.save(result, data)
    log.info(json.dumps({"event": "processed", "id": doc_id, "type": result.classification.doc_type, "engine": result.engine,
                         "pages": result.pages, "ocr_pages": result.ocr_pages, "needs_review": result.needs_review,
                         "ms": result.timings_ms.get("total")}))
    return {"id": doc_id, "result": result.model_dump()}


@app.get("/api/documents")
def list_documents(limit: int = Query(100, ge=1, le=1000), doc_type: str | None = None,
                   status: Literal["needs_review", "clean", "approved"] | None = None) -> list[dict]:
    return store.list(limit, doc_type, status)


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: int) -> dict:
    meta = _doc_or_404(doc_id)
    return {**meta, "result": store.result(doc_id).model_dump(), "corrections": store.corrections(doc_id)}


@app.get("/api/documents/{doc_id}/pdf")
def get_pdf(doc_id: int) -> Response:
    meta = _doc_or_404(doc_id)
    return Response(store.pdf(doc_id), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{Path(meta["filename"]).name}"'})


@app.get("/api/documents/{doc_id}/pages/{page}")
def get_page(doc_id: int, page: int, width: int = Query(900, ge=200, le=2000)) -> Response:
    _doc_or_404(doc_id)
    pdf = store.pdf(doc_id)
    if not 0 <= page < page_count(pdf):
        raise HTTPException(404, "page out of range")
    return Response(render_page(pdf, page, width), media_type="image/png")


class Correction(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict, description='{"invoice_number": "INV-1001"}; empty clears a field')
    cells: list[dict] = Field(default_factory=list, description='[{"table": "transactions", "row": 0, "column": "debit", "value": "12.50"}]')
    reviewer: str = Field("reviewer", max_length=60)
    note: str = Field("", max_length=500)


@app.post("/api/documents/{doc_id}/corrections")
def correct(doc_id: int, body: Correction) -> dict:
    _doc_or_404(doc_id)
    try:
        result = store.correct(doc_id, body.fields, body.cells, body.reviewer, body.note)
    except CorrectionError as e:
        raise HTTPException(422, str(e)) from e
    return {"id": doc_id, "result": result.model_dump(), "corrections": store.corrections(doc_id)}


@app.get("/api/documents/{doc_id}/corrections")
def corrections(doc_id: int) -> list[dict]:
    _doc_or_404(doc_id)
    return store.corrections(doc_id)


class Reprocess(BaseModel):
    doc_type: str | None = None
    engine: Literal["auto", "lite", "docling"] | None = None
    reviewer: str = Field("reviewer", max_length=60)


@app.post("/api/documents/{doc_id}/reprocess")
def reprocess(doc_id: int, body: Reprocess) -> dict:
    """Run extraction again, e.g. with the document type chosen by the reviewer."""
    meta = _doc_or_404(doc_id)
    if body.doc_type and body.doc_type not in FIELD_SPECS:
        raise HTTPException(422, f"unknown doc_type '{body.doc_type}'")
    try:
        result = process(store.pdf(doc_id), meta["filename"], engine=body.engine, doc_type=body.doc_type)
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    store.set_type(doc_id, result, body.reviewer)
    return {"id": doc_id, "result": result.model_dump()}


class Approve(BaseModel):
    reviewer: str = Field("reviewer", max_length=60)
    note: str = Field("", max_length=500)


@app.post("/api/documents/{doc_id}/approve")
def approve(doc_id: int, body: Approve) -> dict:
    _doc_or_404(doc_id)
    store.approve(doc_id, body.reviewer, body.note)
    return store.get(doc_id)


@app.get("/api/documents/{doc_id}/export")
def export_document(doc_id: int, format: Literal["json", "csv", "xlsx"] = "json") -> Response:
    meta = _doc_or_404(doc_id)
    result, corr = store.result(doc_id), store.corrections(doc_id)
    stem = Path(meta["filename"]).stem
    if format == "json":
        return Response(export.to_json(result, corr), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.json"'})
    if format == "csv":
        return Response(export.to_csv_zip(result), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{stem}_csv.zip"'})
    return Response(export.to_xlsx(result, corr), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})


# ----------------------------------------------------------------------------- reporting


@app.get("/api/stats")
def stats() -> dict:
    return store.stats()


@app.get("/api/evaluation")
def evaluation() -> dict:
    """Committed evaluation results (eval/run_eval.py), aggregates only."""
    out = {}
    for p in sorted(RESULTS_DIR.glob("*.json")) + sorted((RESULTS_DIR / "history").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        key = p.stem if p.parent == RESULTS_DIR else f"history/{p.stem}"
        out[key] = {k: d.get(k) for k in ("set", "engine", "llm_assist", "builtin_vocabulary", "generated_at", "platform")} | {"aggregate": d["aggregate"]}
    return out


@app.exception_handler(KeyError)
async def not_found(_request: Request, exc: KeyError):
    return JSONResponse({"detail": f"not found: {exc}"}, status_code=404)
