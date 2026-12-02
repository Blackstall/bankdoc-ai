"""SQLite processing history and correction audit.

documents   one row per processed upload: metadata, the current result (JSON) and the PDF itself
corrections append-only: every reviewer change with the old and new value; never updated or deleted
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from bankdoc import config
from bankdoc.extract import COLUMN_KINDS, PARSERS, _cell, _id_parser
from bankdoc.pipeline import apply_validation
from bankdoc.schemas import FIELD_SPECS, TABLE_SPECS, ExtractionResult, FieldValue

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id        TEXT NOT NULL,          -- sha256 prefix of the file
    filename      TEXT NOT NULL,
    uploaded_at   TEXT NOT NULL,
    engine        TEXT NOT NULL,
    doc_type      TEXT NOT NULL,
    pages         INTEGER NOT NULL,
    ocr_pages     INTEGER NOT NULL,
    status        TEXT NOT NULL,          -- needs_review | clean | approved
    result_json   TEXT NOT NULL,
    pdf           BLOB NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id),
    at          TEXT NOT NULL,
    reviewer    TEXT NOT NULL,
    target      TEXT NOT NULL,            -- "field:<name>", "cell:<table>:<row>:<column>", "type", "approve"
    old_value   TEXT,
    new_value   TEXT,
    note        TEXT
);
CREATE INDEX IF NOT EXISTS ix_corrections_doc ON corrections(document_id);
CREATE TRIGGER IF NOT EXISTS corrections_no_update BEFORE UPDATE ON corrections
    BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
CREATE TRIGGER IF NOT EXISTS corrections_no_delete BEFORE DELETE ON corrections
    BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
"""

_lock = threading.Lock()


def _typed(kind: str, text: str):
    """Reviewer input is typed, not printed: accept "34000", "RM 1,200.5", "-12" as well as printed formats."""
    if kind in ("amount", "signed", "percent"):
        t = re.sub(r"(?i)\b(rm|myr)\b|%", "", text).replace(",", "").strip()
        try:
            v = float(t[1:-1]) * -1 if t.startswith("(") and t.endswith(")") else float(t)
            return abs(v) if kind == "amount" else v
        except ValueError:
            return None
    if kind == "int":
        return int(text.replace(",", "")) if re.fullmatch(r"\d[\d,]*", text.strip()) else None
    return None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class CorrectionError(ValueError):
    pass


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else config.STATE_DIR / "bankdoc.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        with _lock:
            con = sqlite3.connect(self.path)
            con.row_factory = sqlite3.Row
            try:
                yield con
                con.commit()
            finally:
                con.close()

    # ------------------------------------------------------------------ write

    def save(self, result: ExtractionResult, pdf: bytes) -> int:
        now = _now()
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO documents (doc_id, filename, uploaded_at, engine, doc_type, pages, ocr_pages, status, result_json, pdf, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (result.doc_id, result.filename, now, result.engine, result.classification.doc_type, result.pages, result.ocr_pages,
                 "needs_review" if result.needs_review else "clean", result.model_dump_json(), pdf, now))
            return int(cur.lastrowid)

    def _update(self, db, doc_id: int, result: ExtractionResult, status: str | None = None) -> None:
        status = status or ("needs_review" if result.needs_review else "clean")
        db.execute("UPDATE documents SET result_json=?, doc_type=?, status=?, updated_at=? WHERE id=?",
                   (result.model_dump_json(), result.classification.doc_type, status, _now(), doc_id))

    def correct(self, doc_id: int, fields: dict[str, str | None] | None = None, cells: list[dict] | None = None,
                reviewer: str = "reviewer", note: str = "") -> ExtractionResult:
        """Apply reviewer corrections, re-run validation, and log every change.

        fields: {"invoice_number": "INV-1"}; a value of None or "" clears the field.
        cells:  [{"table": "transactions", "row": 3, "column": "debit", "value": "120.00"}]; row == len(rows) appends a row.
        """
        result = self.result(doc_id)
        dtype = result.classification.doc_type
        specs = FIELD_SPECS.get(dtype, {})
        log = []
        for name, raw in (fields or {}).items():
            if name not in specs:
                raise CorrectionError(f"unknown field '{name}' for {dtype}")
            kind = specs[name][0]
            parser = _id_parser(name) if kind == "id" else PARSERS[kind]
            raw_s = (raw or "").strip()
            value = (_typed(kind, raw_s) if kind in ("amount", "percent", "int") else None) if raw_s else None
            if raw_s and value is None:
                value = parser(raw_s)
            if raw_s and value is None:
                if kind == "id":
                    value = raw_s.upper().replace(" ", "")
                else:
                    raise CorrectionError(f"'{raw_s}' is not a valid {kind} for {name}")
            old = result.fields.get(name)
            if old is not None and old.value == value:
                continue
            log.append((f"field:{name}", None if old is None else old.value, value))
            result.fields[name] = FieldValue(value=value, raw=raw_s or None, confidence=1.0, source="corrected by reviewer",
                                             status="corrected" if value is not None else "missing")
        for c in cells or []:
            table, col = c.get("table"), c.get("column")
            cols = TABLE_SPECS.get(dtype, {}).get(table)
            if cols is None or col not in cols:
                raise CorrectionError(f"unknown table/column {table}.{col}")
            rows = result.tables.setdefault(table, [])
            i = int(c.get("row", -1))
            if i == len(rows):
                rows.append({k: None for k in cols})
            if not 0 <= i < len(rows):
                raise CorrectionError(f"row {i} out of range for {table}")
            raw_s = str(c.get("value") or "").strip()
            kind = COLUMN_KINDS.get(col, "text")
            value = (_typed(kind, raw_s) if kind in ("amount", "signed", "int") else None) if raw_s else None
            if raw_s and value is None:
                value = _cell(kind, raw_s)
            if raw_s and value is None:
                raise CorrectionError(f"'{raw_s}' is not a valid {kind} for {table}.{col}")
            if rows[i].get(col) == value:
                continue
            log.append((f"cell:{table}:{i}:{col}", rows[i].get(col), value))
            rows[i][col] = value
            rows[i]["_corrected"] = True
        apply_validation(result)
        with self._db() as db:
            for target, old, new in log:
                db.execute("INSERT INTO corrections (document_id, at, reviewer, target, old_value, new_value, note) VALUES (?,?,?,?,?,?,?)",
                           (doc_id, _now(), reviewer, target, json.dumps(old), json.dumps(new), note))
            self._update(db, doc_id, result)
        return result

    def set_type(self, doc_id: int, result: ExtractionResult, reviewer: str = "reviewer") -> None:
        """Replace the result after the reviewer re-ran extraction with another document type."""
        old = self.result(doc_id).classification.doc_type
        with self._db() as db:
            db.execute("INSERT INTO corrections (document_id, at, reviewer, target, old_value, new_value, note) VALUES (?,?,?,?,?,?,?)",
                       (doc_id, _now(), reviewer, "type", json.dumps(old), json.dumps(result.classification.doc_type), "re-extracted"))
            self._update(db, doc_id, result)

    def approve(self, doc_id: int, reviewer: str = "reviewer", note: str = "") -> None:
        result = self.result(doc_id)
        with self._db() as db:
            db.execute("INSERT INTO corrections (document_id, at, reviewer, target, old_value, new_value, note) VALUES (?,?,?,?,?,?,?)",
                       (doc_id, _now(), reviewer, "approve", None, json.dumps("approved"), note))
            self._update(db, doc_id, result, status="approved")

    # ------------------------------------------------------------------ read

    def list(self, limit: int = 100, doc_type: str | None = None, status: str | None = None) -> list[dict]:
        q = "SELECT id, doc_id, filename, uploaded_at, updated_at, engine, doc_type, pages, ocr_pages, status FROM documents"
        cond, args = [], []
        if doc_type:
            cond.append("doc_type=?")
            args.append(doc_type)
        if status:
            cond.append("status=?")
            args.append(status)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY id DESC LIMIT ?"
        with self._db() as db:
            rows = [dict(r) for r in db.execute(q, (*args, limit))]
            counts = dict(db.execute("SELECT document_id, COUNT(*) FROM corrections WHERE target NOT IN ('approve') GROUP BY document_id").fetchall())
        for r in rows:
            r["corrections"] = counts.get(r["id"], 0)
        return rows

    def get(self, doc_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT id, doc_id, filename, uploaded_at, updated_at, engine, doc_type, status FROM documents WHERE id=?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def result(self, doc_id: int) -> ExtractionResult:
        with self._db() as db:
            row = db.execute("SELECT result_json FROM documents WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise KeyError(doc_id)
        return ExtractionResult.model_validate_json(row["result_json"])

    def pdf(self, doc_id: int) -> bytes:
        with self._db() as db:
            row = db.execute("SELECT pdf FROM documents WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise KeyError(doc_id)
        return bytes(row["pdf"])

    def corrections(self, doc_id: int | None = None) -> list[dict]:
        q = "SELECT * FROM corrections" + (" WHERE document_id=?" if doc_id is not None else "") + " ORDER BY id"
        with self._db() as db:
            rows = [dict(r) for r in db.execute(q, (doc_id,) if doc_id is not None else ())]
        for r in rows:
            for k in ("old_value", "new_value"):
                r[k] = json.loads(r[k]) if r[k] is not None else None
        return rows

    def stats(self) -> dict:
        with self._db() as db:
            by_status = dict(db.execute("SELECT status, COUNT(*) FROM documents GROUP BY status").fetchall())
            by_type = dict(db.execute("SELECT doc_type, COUNT(*) FROM documents GROUP BY doc_type").fetchall())
            n_corr = db.execute("SELECT COUNT(*) FROM corrections WHERE target LIKE 'field:%' OR target LIKE 'cell:%'").fetchone()[0]
            top = db.execute("SELECT target, COUNT(*) n FROM corrections WHERE target LIKE 'field:%' GROUP BY target ORDER BY n DESC LIMIT 10").fetchall()
        return {"documents": sum(by_status.values()), "by_status": by_status, "by_type": by_type, "corrections": n_corr,
                "most_corrected_fields": {t.split(":", 1)[1]: n for t, n in top}}
