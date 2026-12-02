"""API, store (corrections, audit), exports."""

import io
import json
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api.main import app
from bankdoc.store import CorrectionError, Store, _typed
from conftest import dev_pdf

client = TestClient(app)


@pytest.fixture(scope="module")
def doc_id():
    data, name = dev_pdf("D001")
    r = client.post("/api/documents", files={"file": (name, data, "application/pdf")}, data={"engine": "lite"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["result"]["classification"]["doc_type"] == "bank_statement"
    return body["id"]


def test_health_and_schema():
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["llm"] == "none"
    s = client.get("/api/schema").json()
    assert set(s) == {"bank_statement", "invoice", "financial_statement", "company_registration", "transaction_report"}


def test_upload_rejects_non_pdf():
    r = client.post("/api/documents", files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert r.status_code == 422


def test_correction_revalidates_and_is_logged(doc_id):
    before = client.get(f"/api/documents/{doc_id}").json()
    closing = before["result"]["fields"]["closing_balance"]["value"]
    r = client.post(f"/api/documents/{doc_id}/corrections", json={"fields": {"closing_balance": "1000"}, "reviewer": "tester"})
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["fields"]["closing_balance"] == {**res["fields"]["closing_balance"], "value": 1000.0, "status": "corrected"}
    checks = {c["id"]: c["status"] for c in res["validation"]}
    assert checks["STMT_BALANCE_EQUATION"] == "fail"
    log = client.get(f"/api/documents/{doc_id}/corrections").json()
    assert log[-1]["target"] == "field:closing_balance" and log[-1]["old_value"] == closing and log[-1]["new_value"] == 1000.0
    # put it back: the check passes again, and both changes stay in the log
    r = client.post(f"/api/documents/{doc_id}/corrections", json={"fields": {"closing_balance": str(closing)}})
    assert {c["id"]: c["status"] for c in r.json()["result"]["validation"]}["STMT_BALANCE_EQUATION"] == "pass"
    assert len(client.get(f"/api/documents/{doc_id}/corrections").json()) == 2


def test_cell_correction_and_bad_input(doc_id):
    r = client.post(f"/api/documents/{doc_id}/corrections", json={"cells": [{"table": "transactions", "row": 0, "column": "description", "value": "Edited"}]})
    assert r.status_code == 200
    assert r.json()["result"]["tables"]["transactions"][0]["description"] == "Edited"
    assert client.post(f"/api/documents/{doc_id}/corrections", json={"fields": {"opening_balance": "lots"}}).status_code == 422
    assert client.post(f"/api/documents/{doc_id}/corrections", json={"fields": {"no_such_field": "1"}}).status_code == 422
    assert client.post(f"/api/documents/{doc_id}/corrections", json={"cells": [{"table": "transactions", "row": 999, "column": "debit", "value": "1"}]}).status_code == 422


def test_exports(doc_id):
    j = client.get(f"/api/documents/{doc_id}/export", params={"format": "json"})
    body = json.loads(j.content)
    assert body["document"]["type"] == "bank_statement" and body["tables"]["transactions"] and body["disclaimer"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/documents/{doc_id}/export", params={"format": "csv"}).content))
    assert {"fields.csv", "transactions.csv", "validation.csv"} <= set(z.namelist())
    assert z.read("transactions.csv").decode().splitlines()[0] == "date,description,debit,credit,balance"
    wb = load_workbook(io.BytesIO(client.get(f"/api/documents/{doc_id}/export", params={"format": "xlsx"}).content))
    assert {"Fields", "Transactions", "Validation", "About"} <= set(wb.sheetnames)


def test_preview_history_approve(doc_id):
    assert client.get(f"/api/documents/{doc_id}/pages/0").headers["content-type"] == "image/png"
    assert client.get(f"/api/documents/{doc_id}/pages/99").status_code == 404
    assert client.get("/api/documents/99999").status_code == 404
    assert client.post(f"/api/documents/{doc_id}/approve", json={"reviewer": "tester"}).json()["status"] == "approved"
    docs = client.get("/api/documents", params={"status": "approved"}).json()
    assert any(d["id"] == doc_id for d in docs)
    assert client.get("/api/stats").json()["by_status"]["approved"] >= 1


def test_reprocess_with_other_type(doc_id):
    r = client.post(f"/api/documents/{doc_id}/reprocess", json={"doc_type": "invoice"})
    assert r.json()["result"]["classification"]["doc_type"] == "invoice"
    assert client.get(f"/api/documents/{doc_id}/corrections").json()[-1]["target"] == "type"
    client.post(f"/api/documents/{doc_id}/reprocess", json={"doc_type": "bank_statement"})


def test_audit_log_is_append_only(tmp_path):
    store = Store(tmp_path / "t.db")
    data, name = dev_pdf("D009")
    from bankdoc.pipeline import process

    i = store.save(process(data, name, engine="lite", llm=False), data)
    store.correct(i, {"invoice_number": "INV-9"})
    con = sqlite3.connect(tmp_path / "t.db")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM corrections")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE corrections SET new_value='x'")
    with pytest.raises(CorrectionError):
        store.correct(i, {"invoice_date": "yesterday-ish"})


def test_typed_reviewer_numbers():
    assert _typed("amount", "34000") == 34000.0
    assert _typed("amount", "RM 1,200.50") == 1200.5
    assert _typed("signed", "(12.50)") == -12.5
    assert _typed("int", "1,200") == 1200
    assert _typed("amount", "n/a") is None


def test_evaluation_endpoint_lists_committed_runs():
    runs = client.get("/api/evaluation").json()
    assert "dev_lite" in runs and "history/test_lite_run1_rules_only" in runs
