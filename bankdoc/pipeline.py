"""PDF -> parsed text -> document type -> fields and tables -> validation."""

from __future__ import annotations

import hashlib
import logging
import os
import time

from bankdoc.classify import classify
from bankdoc.engines import get_engine
from bankdoc.extract import extract
from bankdoc.schemas import FIELD_SPECS, ExtractionResult
from bankdoc.validate import validate

REVIEW_BELOW = 0.8
USE_LLM = os.environ.get("BANKDOC_LLM_ASSIST", "auto").lower() != "off"
log = logging.getLogger("bankdoc.pipeline")


def values_of(fields) -> dict:
    return {k: (f.value if hasattr(f, "value") else f.get("value")) for k, f in fields.items()}


def clean_tables(tables: dict) -> dict:
    return {k: [{c: v for c, v in r.items() if not c.startswith("_")} for r in rows] for k, rows in tables.items()}


def apply_validation(result: ExtractionResult) -> ExtractionResult:
    result.validation = validate(result.classification.doc_type, values_of(result.fields), clean_tables(result.tables))
    flagged = {f for c in result.validation if c.status == "fail" for f in c.fields}
    for name, fv in result.fields.items():
        if fv.status == "corrected":
            continue
        if fv.value is None:
            fv.status = "missing"
        elif name in flagged:
            fv.status, fv.note = "review", "involved in a failed validation check"
        else:
            fv.status = "ok" if fv.confidence >= REVIEW_BELOW else "review"
            fv.note = "" if fv.status == "ok" else "low extraction confidence"
    return result


def _needs_assist(doc_type: str, fields: dict, tables: dict) -> bool:
    from bankdoc.schemas import TABLE_SPECS

    missing = any(req and (fields.get(f) is None or fields[f].value is None) for f, (_k, req, _l) in FIELD_SPECS[doc_type].items())
    return missing or any(not tables.get(t) for t in TABLE_SPECS.get(doc_type, {}))


def assist(doc_type: str, parsed, fields: dict, tables: dict, builtin: bool = True) -> tuple[dict, dict, dict]:
    """LLM label mapping for fields/columns the rules missed; values are still read by the extraction code."""
    from bankdoc import llm_map

    t0 = time.perf_counter()
    try:
        mapping = llm_map.map_labels(doc_type, parsed, fields if builtin else {}, tables if builtin else {}, builtin=builtin)
    except Exception as e:  # noqa: BLE001 - any LLM/network failure: keep the rule-based result
        log.warning("LLM mapping failed: %s", e)
        return fields, tables, {"used": False, "error": str(e)[:200]}
    if not mapping or not (mapping["fields"] or mapping["columns"]):
        return fields, tables, {"used": True, "mapped": {}, **(mapping.get("meta") or {})}
    f2, t2 = extract(doc_type, parsed, extra=mapping, builtin=builtin)
    gained = []
    for k, v in f2.items():
        if (fields.get(k) is None or fields[k].value is None) and v.value is not None:
            fields[k] = v
            gained.append(k)
    for k, rows in t2.items():
        if not tables.get(k) and rows:
            tables[k] = rows
            gained.append(f"table:{k}")
    meta = {"used": True, "mapped": {**mapping["fields"], **{f"{k.split('@')[0]}.{c}": v for k, d in mapping["columns"].items() for c, v in d.items()}},
            "gained": gained, **mapping["meta"], "total_ms": round((time.perf_counter() - t0) * 1000, 1)}
    return fields, tables, meta


def process(data: bytes, filename: str, engine: str | None = None, doc_type: str | None = None, llm: bool | None = None,
            builtin: bool = True) -> ExtractionResult:
    eng = get_engine(engine)
    t0 = time.perf_counter()
    parsed = eng.parse(data)
    t1 = time.perf_counter()
    cls = classify(parsed.full_text + "\n" + "\n".join(parsed.texts))
    if doc_type and doc_type in FIELD_SPECS:  # reviewer override
        cls.doc_type, cls.confidence, cls.evidence = doc_type, 1.0, ["set by reviewer"]
    use_llm = USE_LLM if llm is None else llm
    if use_llm:
        from bankdoc import llm_map

        use_llm = llm_map.provider() is not None
    assist_meta: dict = {}
    if cls.doc_type == "unknown" and use_llm:
        try:
            guess = llm_map.classify_type(parsed)
        except Exception as e:  # noqa: BLE001
            guess, assist_meta["classify_error"] = None, str(e)[:200]
        if guess:
            cls.doc_type, cls.confidence, cls.evidence = guess, 0.5, ["classified by LLM (keywords were inconclusive)"]
    t2 = time.perf_counter()
    if cls.doc_type in FIELD_SPECS:
        fields, tables = extract(cls.doc_type, parsed, builtin=builtin)
        if use_llm and (not builtin or _needs_assist(cls.doc_type, fields, tables)):
            fields, tables, meta = assist(cls.doc_type, parsed, fields, tables, builtin=builtin)
            assist_meta.update(meta)
    else:
        fields, tables = {}, {}
    t3 = time.perf_counter()
    warnings = []
    if parsed.ocr_pages:
        warnings.append(f"Page(s) {', '.join(map(str, parsed.ocr_pages))} have no text layer and were read with OCR; check values carefully.")
    if cls.doc_type == "unknown":
        warnings.append("Document type not recognised. Choose the type manually to extract fields.")
    if assist_meta.get("gained"):
        warnings.append("Some labels were not in the built-in vocabulary and were matched by the LLM; those values are marked for review.")
    result = ExtractionResult(
        doc_id=hashlib.sha256(data).hexdigest()[:12],
        filename=filename,
        engine=parsed.engine,
        pages=parsed.pages,
        ocr_pages=len(parsed.ocr_pages),
        classification=cls,
        fields=fields,
        tables=tables,
        raw_tables=[{"page": t.page, "columns": t.columns, "rows": t.rows, "source": t.source} for t in parsed.tables],
        validation=[],
        timings_ms={**{k: round(v, 1) for k, v in parsed.timings_ms.items()}, "total_parse": round((t1 - t0) * 1000, 1),
                    "classify": round((t2 - t1) * 1000, 1), "extract": round((t3 - t2) * 1000, 1)},
        warnings=warnings,
        assist=assist_meta,
    )
    apply_validation(result)
    result.timings_ms["total"] = round((time.perf_counter() - t0) * 1000, 1)
    return result
