"""Field validation: arithmetic and consistency checks per document type.

Checks only use the values printed in the document (or corrected by a reviewer), so a failure means the document
does not add up or a field was read wrongly. Either way a person should look at it.
"""

from __future__ import annotations

import re
from datetime import date

from bankdoc.schemas import FIELD_SPECS, CheckResult

TOL = 0.011


def _close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol


def _d(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) else v
    except (TypeError, ValueError):
        return None


class _Checks:
    def __init__(self, values: dict, tables: dict):
        self.v, self.t, self.out = values, tables, []

    def add(self, cid, ok, msg_ok, msg_fail, fields):
        self.out.append(CheckResult(id=cid, status="pass" if ok else "fail", message=msg_ok if ok else msg_fail, fields=fields))

    def skip(self, cid, why, fields):
        self.out.append(CheckResult(id=cid, status="skipped", message=why, fields=fields))

    def have(self, *names):
        return all(self.v.get(n) is not None for n in names)


def _money(x) -> str:
    return f"{x:,.2f}" if isinstance(x, (int, float)) else str(x)


def required_fields(doc_type: str, values: dict) -> CheckResult:
    missing = [n for n, (_, req, _) in FIELD_SPECS.get(doc_type, {}).items() if req and values.get(n) in (None, "")]
    if missing:
        return CheckResult(id="REQUIRED_FIELDS", status="fail", message=f"Missing required field(s): {', '.join(missing)}", fields=missing)
    return CheckResult(id="REQUIRED_FIELDS", status="pass", message="All required fields are present")


def formats(doc_type: str, values: dict) -> CheckResult:
    bad = []
    for n, (kind, _, _) in FIELD_SPECS.get(doc_type, {}).items():
        v = values.get(n)
        if v is None:
            continue
        if kind == "date" and _d(v) is None:
            bad.append(n)
        elif kind in ("amount", "percent") and not isinstance(v, (int, float)):
            bad.append(n)
        elif kind == "int" and not isinstance(v, int):
            bad.append(n)
        elif n.endswith("registration_no") and not re.fullmatch(r"\d{12}", str(v)):
            bad.append(n)
        elif n == "account_number" and not re.fullmatch(r"[X\d]{4}-[X\d]{4}-\d{4}", str(v)):
            bad.append(n)
    if bad:
        return CheckResult(id="FIELD_FORMATS", status="fail", message=f"Unexpected format: {', '.join(bad)}", fields=bad)
    return CheckResult(id="FIELD_FORMATS", status="pass", message="Dates, amounts and identifiers have valid formats")


def _bank_statement(c: _Checks):
    v, rows = c.v, c.t.get("transactions") or []
    debits = sum(r.get("debit") or 0 for r in rows)
    credits = sum(r.get("credit") or 0 for r in rows)
    if c.have("opening_balance", "closing_balance") and rows:
        exp = round(v["opening_balance"] + credits - debits, 2)
        c.add("STMT_BALANCE_EQUATION", _close(exp, v["closing_balance"]),
              f"Opening {_money(v['opening_balance'])} + credits {_money(credits)} - debits {_money(debits)} = closing {_money(v['closing_balance'])}",
              f"Opening + credits - debits = {_money(exp)}, but the closing balance shown is {_money(v['closing_balance'])}",
              ["opening_balance", "closing_balance"])
    else:
        c.skip("STMT_BALANCE_EQUATION", "Needs opening and closing balances and the transaction table", ["opening_balance", "closing_balance"])
    if rows and v.get("opening_balance") is not None and all(r.get("balance") is not None for r in rows):
        bal, breaks = v["opening_balance"], []
        for i, r in enumerate(rows):
            bal = round(bal + (r.get("credit") or 0) - (r.get("debit") or 0), 2)
            if not _close(bal, r["balance"]):
                breaks.append(i + 1)
                bal = r["balance"]
        c.add("STMT_RUNNING_BALANCE", not breaks, f"All {len(rows)} running balances agree with the transactions",
              f"Running balance does not follow from the transactions at row(s) {', '.join(map(str, breaks[:6]))}", ["transactions"])
    else:
        c.skip("STMT_RUNNING_BALANCE", "Needs the opening balance and a balance on every row", ["transactions"])
    if c.have("total_debits", "total_credits") and rows:
        ok = _close(debits, v["total_debits"]) and _close(credits, v["total_credits"])
        c.add("STMT_TOTALS", ok, "Debit and credit totals match the rows",
              f"Rows sum to debits {_money(debits)} / credits {_money(credits)}; totals shown are {_money(v['total_debits'])} / {_money(v['total_credits'])}",
              ["total_debits", "total_credits"])
    s, e = _d(v.get("statement_period_start")), _d(v.get("statement_period_end"))
    if s and e:
        outside = [r["date"] for r in rows if _d(r.get("date")) and not (s <= _d(r["date"]) <= e)]
        c.add("STMT_PERIOD", s <= e and not outside, "Period is valid and every transaction falls inside it",
              f"Period {s} to {e} is invalid or {len(outside)} transaction(s) fall outside it", ["statement_period_start", "statement_period_end"])


def _invoice(c: _Checks):
    v, rows = c.v, c.t.get("line_items") or []
    full = [r for r in rows if all(r.get(k) is not None for k in ("quantity", "unit_price", "amount"))]
    if full:
        bad = [i + 1 for i, r in enumerate(full) if not _close(r["quantity"] * r["unit_price"], r["amount"], 0.02)]
        c.add("INV_LINE_AMOUNTS", not bad, f"Quantity x unit price = amount on all {len(full)} lines",
              f"Quantity x unit price does not equal the amount on line(s) {', '.join(map(str, bad))}", ["line_items"])
    else:
        c.skip("INV_LINE_AMOUNTS", "No complete line items", ["line_items"])
    if rows and c.have("subtotal") and all(r.get("amount") is not None for r in rows):
        s = round(sum(r["amount"] for r in rows), 2)
        c.add("INV_SUBTOTAL", _close(s, v["subtotal"]), f"Line amounts sum to the subtotal {_money(s)}",
              f"Line amounts sum to {_money(s)}, but the subtotal shown is {_money(v['subtotal'])}", ["subtotal", "line_items"])
    else:
        c.skip("INV_SUBTOTAL", "Needs the subtotal and every line amount", ["subtotal"])
    if c.have("subtotal", "tax_rate", "tax_amount"):
        exp = round(v["subtotal"] * v["tax_rate"] / 100, 2)
        c.add("INV_TAX", _close(exp, v["tax_amount"], 0.02), f"Tax {v['tax_rate']:g}% of {_money(v['subtotal'])} = {_money(v['tax_amount'])}",
              f"Tax at {v['tax_rate']:g}% should be {_money(exp)}, but {_money(v['tax_amount'])} is shown", ["tax_amount", "tax_rate"])
    if c.have("subtotal", "total_amount"):
        exp = round(v["subtotal"] + (v.get("tax_amount") or 0), 2)
        c.add("INV_TOTAL", _close(exp, v["total_amount"]), f"Subtotal + tax = total {_money(v['total_amount'])}",
              f"Subtotal + tax = {_money(exp)}, but the total shown is {_money(v['total_amount'])}", ["total_amount"])
    else:
        c.skip("INV_TOTAL", "Needs subtotal and total", ["total_amount"])
    i, d = _d(v.get("invoice_date")), _d(v.get("due_date"))
    if i and d:
        c.add("INV_DATES", d >= i, "Due date is on or after the invoice date", f"Due date {d} is before the invoice date {i}", ["due_date"])


def _financial(c: _Checks):
    v = c.v
    pairs = [
        ("FS_GROSS_PROFIT", ("revenue", "cost_of_sales", "gross_profit"), lambda: v["revenue"] - v["cost_of_sales"], "gross_profit", "Revenue - cost of sales"),
        ("FS_PBT", ("gross_profit", "operating_expenses", "profit_before_tax"), lambda: v["gross_profit"] - v["operating_expenses"], "profit_before_tax", "Gross profit - operating expenses"),
        ("FS_NET_PROFIT", ("profit_before_tax", "tax_expense", "net_profit"), lambda: v["profit_before_tax"] - v["tax_expense"], "net_profit", "Profit before tax - tax"),
        ("FS_BALANCE_SHEET", ("total_assets", "total_liabilities", "total_equity"), lambda: v["total_liabilities"] + v["total_equity"], "total_assets", "Liabilities + equity"),
    ]
    for cid, need, f, target, label in pairs:
        if c.have(*need):
            exp = round(f(), 2)
            c.add(cid, _close(exp, v[target], 1.0), f"{label} = {_money(v[target])}", f"{label} = {_money(exp)}, but {_money(v[target])} is shown", list(need))
        else:
            c.skip(cid, f"Needs {', '.join(need)}", list(need))


def _registration(c: _Checks):
    v, rows = c.v, c.t.get("directors") or []
    inc = _d(v.get("incorporation_date"))
    reg = str(v.get("registration_no") or "")
    if inc and re.fullmatch(r"\d{12}", reg):
        c.add("REG_NUMBER_YEAR", reg[:4] == str(inc.year), f"Registration number starts with the incorporation year {inc.year}",
              f"Registration number {reg} starts with {reg[:4]}, but the company was incorporated in {inc.year}", ["registration_no", "incorporation_date"])
    else:
        c.skip("REG_NUMBER_YEAR", "Needs a 12-digit registration number and the incorporation date", ["registration_no"])
    c.add("REG_DIRECTORS_PRESENT", len(rows) >= 1, f"{len(rows)} director(s) listed", "No directors found", ["directors"])
    if inc and rows:
        early = [r["name"] for r in rows if _d(r.get("appointment_date")) and _d(r["appointment_date"]) < inc]
        c.add("REG_APPOINTMENT_DATES", not early, "No director was appointed before incorporation",
              f"Appointed before incorporation: {', '.join(early)}", ["directors", "incorporation_date"])


def _txn_report(c: _Checks):
    v, rows = c.v, c.t.get("transactions") or []
    if v.get("total_count") is not None and rows:
        c.add("TXR_COUNT", v["total_count"] == len(rows), f"{len(rows)} rows, as stated",
              f"The report states {v['total_count']} transactions but lists {len(rows)}", ["total_count"])
    else:
        c.skip("TXR_COUNT", "Needs the stated count and the table", ["total_count"])
    if v.get("total_amount") is not None and rows and all(r.get("amount") is not None for r in rows):
        s = round(sum(r["amount"] for r in rows), 2)
        c.add("TXR_TOTAL", _close(s, v["total_amount"]), f"Row amounts sum to {_money(s)}",
              f"Row amounts sum to {_money(s)}, but the total shown is {_money(v['total_amount'])}", ["total_amount"])
    else:
        c.skip("TXR_TOTAL", "Needs the stated total and every row amount", ["total_amount"])
    s, e = _d(v.get("period_start")), _d(v.get("period_end"))
    if s and e:
        outside = [r["reference"] for r in rows if _d(r.get("date")) and not (s <= _d(r["date"]) <= e)]
        c.add("TXR_PERIOD", s <= e and not outside, "Every transaction falls inside the reporting period",
              f"{len(outside)} transaction(s) fall outside {s} to {e}", ["period_start", "period_end"])


RULES = {"bank_statement": _bank_statement, "invoice": _invoice, "financial_statement": _financial,
         "company_registration": _registration, "transaction_report": _txn_report}


def validate(doc_type: str, values: dict, tables: dict) -> list[CheckResult]:
    if doc_type not in RULES:
        return [CheckResult(id="DOC_TYPE", status="fail", message="Document type not recognised; nothing can be validated")]
    c = _Checks(values, tables)
    c.out += [required_fields(doc_type, values), formats(doc_type, values)]
    RULES[doc_type](c)
    return c.out
