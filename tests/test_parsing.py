"""Normalisers, classification and validation rules (no PDFs)."""

import pytest

from bankdoc.classify import classify
from bankdoc.extract import label_match, norm, parse_amount, parse_date, parse_int, parse_period
from bankdoc.validate import validate


@pytest.mark.parametrize("text,expected", [
    ("01/09/2026", "2026-09-01"), ("1 Sep 2026", "2026-09-01"), ("1 September 2026", "2026-09-01"),
    ("2026-09-01", "2026-09-01"), ("Date: 28/02/2026.", "2026-02-28"), ("31/02/2026", None), ("not a date", None),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("1,234.56", 1234.56), ("RM 1,234.56", 1234.56), ("MYR 50,000.00", 50000.0), ("(353,579.07)", -353579.07),
    ("12.30", 12.3), ("abc", None), ("", None),
])
def test_parse_amount(text, expected):
    assert parse_amount(text) == expected


def test_parse_int_and_period():
    assert parse_int("22 transactions") == 22
    assert parse_period("01/09/2026 to 28/09/2026") == ("2026-09-01", "2026-09-28")
    assert parse_period("13/10/2026 - 19/10/2026") == ("2026-10-13", "2026-10-19")


def test_label_match_is_whole_label_not_substring():
    assert label_match("Invoice No.", ["invoice no"])
    assert norm("  Closing   Balance: ") == "closing balance"
    assert not label_match("Opening Balance", ["closing balance"])


@pytest.mark.parametrize("text,expected", [
    ("Statement of Account Opening Balance Closing Balance Debit Credit", "bank_statement"),
    ("Tax Invoice Invoice No Bill To Subtotal Service Tax Total Due", "invoice"),
    ("Statement of Profit or Loss Revenue Gross profit Total assets Total equity", "financial_statement"),
    ("Certificate of Incorporation Registration No Directors Registered Address", "company_registration"),
    ("Transaction Report Reference Channel Counterparty Number of transactions", "transaction_report"),
    ("Dear customer, thank you for your letter about the weather.", "unknown"),
])
def test_classify(text, expected):
    assert classify(text).doc_type == expected


def _stmt(closing=900.0, rows=None):
    values = {"account_holder": "A", "account_number": "XXXX-XXXX-1234", "statement_period_start": "2026-09-01",
              "statement_period_end": "2026-09-28", "opening_balance": 1000.0, "closing_balance": closing,
              "total_debits": 150.0, "total_credits": 50.0}
    rows = rows or [{"date": "2026-09-02", "description": "x", "debit": 150.0, "credit": None, "balance": 850.0},
                    {"date": "2026-09-03", "description": "y", "debit": None, "credit": 50.0, "balance": 900.0}]
    return values, {"transactions": rows}


def test_statement_checks_pass_when_consistent():
    checks = {c.id: c.status for c in validate("bank_statement", *_stmt())}
    assert checks["STMT_BALANCE_EQUATION"] == "pass"
    assert checks["STMT_RUNNING_BALANCE"] == "pass"
    assert checks["STMT_TOTALS"] == "pass"
    assert checks["REQUIRED_FIELDS"] == "pass"


def test_statement_balance_equation_fails_on_wrong_closing():
    checks = {c.id: c for c in validate("bank_statement", *_stmt(closing=950.0))}
    assert checks["STMT_BALANCE_EQUATION"].status == "fail"
    assert "closing_balance" in checks["STMT_BALANCE_EQUATION"].fields


def test_invoice_total_check():
    values = {"supplier_name": "S", "invoice_number": "1", "invoice_date": "2026-01-01", "customer_name": "C",
              "subtotal": 100.0, "tax_rate": 6.0, "tax_amount": 6.0, "total_amount": 107.0}
    rows = [{"description": "a", "quantity": 2, "unit_price": 50.0, "amount": 100.0}]
    checks = {c.id: c.status for c in validate("invoice", values, {"line_items": rows})}
    assert checks["INV_LINE_AMOUNTS"] == "pass"
    assert checks["INV_TAX"] == "pass"
    assert checks["INV_TOTAL"] == "fail"


def test_missing_required_field_reported():
    values, tables = _stmt()
    values["account_number"] = None
    req = next(c for c in validate("bank_statement", values, tables) if c.id == "REQUIRED_FIELDS")
    assert req.status == "fail" and req.fields == ["account_number"]
