"""Synthetic financial documents with ground truth.

Five document types, three layouts each. Layouts A and B are used in the development set; layout C (different label
wording, stacked header fields, different date format) appears only in the held-out test set. A share of documents is
"scanned": rendered to a noisy, slightly rotated image with no text layer, so text must come from OCR. About a quarter
of documents contain a deliberate inconsistency (for example an invoice total that does not add up), recorded in the
ground truth as the validation check that should fail.

Every document carries a "SYNTHETIC DOCUMENT" footer. All names, numbers and organisations are fictional.

    python -m bankdoc.synth            # writes data/dev, data/test and samples/
"""

from __future__ import annotations

import io
import json
import random
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from bankdoc import config

DOC_TYPES = ["bank_statement", "invoice", "financial_statement", "company_registration", "transaction_report"]

# ----------------------------------------------------------------------------- fictional vocab

BANKS = ["Meridian Trust Bank", "Seri Harmoni Bank", "Lautan Capital Bank", "Kenanga Rimba Bank"]  # fictional
FIRST = ["Aiman", "Nurul", "Wei Jie", "Priya", "Hafiz", "Mei Ling", "Arjun", "Siti", "Daniel", "Farah", "Kumar", "Liyana"]
LAST = ["Rahman", "Tan", "Subramaniam", "Abdullah", "Lim", "Ismail", "Wong", "Raj", "Yusof", "Chong", "Hassan", "Ng"]
CO_A = ["Cahaya", "Teratai", "Bukit Indah", "Puncak", "Sinar", "Delima", "Gemilang", "Harmoni", "Seroja", "Mutiara", "Wawasan", "Kenari"]
CO_B = ["Logistics", "Trading", "Engineering", "Foods", "Digital", "Builders", "Textiles", "Agro", "Medical Supplies", "Packaging"]
CO_SUFFIX = ["Sdn. Bhd.", "Sdn. Bhd.", "Enterprise", "Berhad"]
CITIES = ["Shah Alam", "Petaling Jaya", "Johor Bahru", "Ipoh", "Kuching", "Kota Kinabalu", "Seremban", "Kuantan", "Melaka", "Georgetown"]
STREETS = ["Jalan Mawar", "Jalan Kenanga", "Lorong Cempaka", "Jalan Perdana", "Jalan Industri 3", "Persiaran Teknologi"]
ITEMS = [
    ("Corrugated cartons (box of 50)", 45, 160), ("Delivery charges", 80, 450), ("Office chairs", 180, 650),
    ("Network cabling (per metre)", 2, 9), ("Maintenance service (monthly)", 300, 1800), ("Safety helmets", 25, 70),
    ("Printer toner cartridges", 90, 320), ("Consulting hours", 150, 420), ("Pallet racking units", 400, 1500),
    ("Software licence (annual)", 600, 4800), ("Cleaning supplies", 30, 140), ("LED floodlights", 120, 480),
]
STMT_DESC_OUT = ["DuitNow transfer to", "IBG payment to", "Bill payment", "Card purchase", "ATM withdrawal", "Standing order to"]
STMT_DESC_IN = ["Salary credit", "DuitNow transfer from", "IBG credit from", "Cash deposit", "Interest credit", "Refund from"]
CHANNELS = ["Online banking", "Mobile app", "Branch", "ATM", "Card"]
ACTIVITIES = ["Wholesale of industrial supplies", "Software development services", "Food processing", "Freight forwarding",
              "Building construction", "Retail of medical equipment", "Textile manufacturing"]
DESIGNATIONS = ["Director", "Managing Director", "Director", "Executive Director"]

# Label wording per layout. Layout C is held out (used only in the test set).
LABELS = {
    "bank_statement": {
        "A": {"account_holder": "Account Holder", "account_number": "Account Number", "statement_period": "Statement Period",
              "opening_balance": "Opening Balance", "closing_balance": "Closing Balance", "total_debits": "Total Debits",
              "total_credits": "Total Credits", "cols": ["Date", "Description", "Debit", "Credit", "Balance"]},
        "B": {"account_holder": "Customer Name", "account_number": "Account No.", "statement_period": "Period",
              "opening_balance": "Balance Brought Forward", "closing_balance": "Balance Carried Forward",
              "total_debits": "Total Withdrawals", "total_credits": "Total Deposits",
              "cols": ["Txn Date", "Particulars", "Withdrawal", "Deposit", "Balance"]},
        "C": {"account_holder": "Name of Account Holder", "account_number": "Acct. No", "statement_period": "Statement Date Range",
              "opening_balance": "Beginning Balance", "closing_balance": "Ending Balance", "total_debits": "Sum of Debits",
              "total_credits": "Sum of Credits", "cols": ["Posting Date", "Transaction Details", "Money Out", "Money In", "Running Balance"]},
    },
    "invoice": {
        "A": {"supplier_registration_no": "Company Reg. No.", "invoice_number": "Invoice No.", "invoice_date": "Invoice Date",
              "due_date": "Due Date", "customer_name": "Bill To", "subtotal": "Subtotal", "tax": "SST", "total_amount": "Total Amount Due",
              "cols": ["Description", "Qty", "Unit Price", "Amount"]},
        "B": {"supplier_registration_no": "Registration No", "invoice_number": "Invoice Number", "invoice_date": "Date of Issue",
              "due_date": "Payment Due", "customer_name": "Customer", "subtotal": "Sub-total", "tax": "Service Tax",
              "total_amount": "Grand Total", "cols": ["Item", "Quantity", "Rate", "Line Total"]},
        "C": {"supplier_registration_no": "Business Reg.", "invoice_number": "Inv. Ref", "invoice_date": "Issued On",
              "due_date": "Pay By", "customer_name": "Billed To", "subtotal": "Net Amount", "tax": "Tax", "total_amount": "Amount Payable",
              "cols": ["Particulars", "Units", "Price per Unit", "Total"]},
    },
    "financial_statement": {
        "A": {"registration_no": "Company No.", "revenue": "Revenue", "cost_of_sales": "Cost of sales", "gross_profit": "Gross profit",
              "operating_expenses": "Operating expenses", "profit_before_tax": "Profit before tax", "tax_expense": "Income tax expense",
              "net_profit": "Profit for the year", "total_assets": "Total assets", "total_liabilities": "Total liabilities",
              "total_equity": "Total equity"},
        "B": {"registration_no": "Registration No.", "revenue": "Turnover", "cost_of_sales": "Cost of goods sold", "gross_profit": "Gross profit",
              "operating_expenses": "Administrative and other expenses", "profit_before_tax": "Profit before taxation",
              "tax_expense": "Taxation", "net_profit": "Net profit for the financial year", "total_assets": "TOTAL ASSETS",
              "total_liabilities": "TOTAL LIABILITIES", "total_equity": "TOTAL EQUITY"},
        "C": {"registration_no": "Reg. No", "revenue": "Sales", "cost_of_sales": "Direct costs", "gross_profit": "Gross margin",
              "operating_expenses": "Overheads", "profit_before_tax": "Pre-tax profit", "tax_expense": "Tax charge",
              "net_profit": "Profit after tax", "total_assets": "Total assets", "total_liabilities": "Total liabilities",
              "total_equity": "Shareholders' equity"},
    },
    "company_registration": {
        "A": {"company_name": "Company Name", "registration_no": "Registration No.", "incorporation_date": "Date of Incorporation",
              "company_type": "Company Type", "registered_address": "Registered Address", "business_activity": "Nature of Business",
              "share_capital": "Issued Share Capital", "cols": ["Name", "ID No.", "Designation", "Date Appointed"]},
        "B": {"company_name": "Name of Company", "registration_no": "Company Registration Number", "incorporation_date": "Incorporated On",
              "company_type": "Type", "registered_address": "Address of Registered Office", "business_activity": "Principal Activity",
              "share_capital": "Paid-up Capital", "cols": ["Director Name", "Identification", "Position", "Appointment Date"]},
        "C": {"company_name": "Entity Name", "registration_no": "Entity No.", "incorporation_date": "Date Registered",
              "company_type": "Entity Type", "registered_address": "Office Address", "business_activity": "Business Description",
              "share_capital": "Share Capital", "cols": ["Officer", "NRIC/Passport", "Role", "Effective Date"]},
    },
    "transaction_report": {
        "A": {"company_name": "Customer", "account_number": "Account Number", "report_period": "Reporting Period",
              "generated_on": "Generated On", "total_count": "Number of Transactions", "total_amount": "Total Amount",
              "cols": ["Reference", "Date", "Channel", "Counterparty", "Amount", "Status"]},
        "B": {"company_name": "Client", "account_number": "Account", "report_period": "Period Covered", "generated_on": "Report Date",
              "total_count": "Transaction Count", "total_amount": "Total Value", "cols": ["Ref No.", "Value Date", "Channel", "Beneficiary / Payer", "Amount", "Status"]},
        "C": {"company_name": "Account Name", "account_number": "Acct", "report_period": "Date Range", "generated_on": "Printed",
              "total_count": "Records", "total_amount": "Aggregate Amount", "cols": ["Txn ID", "Txn Date", "Via", "Party", "Value", "Result"]},
    },
}
TITLES = {
    "bank_statement": {"A": "Statement of Account", "B": "Account Statement", "C": "Current Account Statement"},
    "invoice": {"A": "TAX INVOICE", "B": "Invoice", "C": "INVOICE"},
    "financial_statement": {"A": "Financial Statements", "B": "Audited Financial Summary", "C": "Annual Financial Report"},
    "company_registration": {"A": "Company Registration Extract", "B": "Certificate of Company Particulars", "C": "Entity Profile Report"},
    "transaction_report": {"A": "Transaction Report", "B": "Transaction Listing", "C": "Payments Activity Report"},
}
DATE_FMT = {"A": "%d/%m/%Y", "B": "%d %b %Y", "C": "%d %B %Y"}
HEADER_STYLE = {"A": "colon", "B": "kv_table", "C": "stacked"}
TABLE_STYLE = {"A": "grid", "B": "plain", "C": "zebra"}

# Which validation check a deliberate inconsistency should trip (see bankdoc/validate.py).
INJECTIONS = {
    "bank_statement": {"closing_balance": ["STMT_BALANCE_EQUATION"], "running_balance": ["STMT_RUNNING_BALANCE"]},
    "invoice": {"total": ["INV_TOTAL"], "line_amount": ["INV_LINE_AMOUNTS", "INV_SUBTOTAL"]},
    "financial_statement": {"balance_sheet": ["FS_BALANCE_SHEET"], "net_profit": ["FS_NET_PROFIT"]},
    "company_registration": {"reg_year": ["REG_NUMBER_YEAR"], "appointment_before_incorporation": ["REG_APPOINTMENT_DATES"]},
    "transaction_report": {"total": ["TXR_TOTAL"], "count": ["TXR_COUNT"]},
}


def money(x: float) -> str:
    return f"{x:,.2f}"


def r2(x: float) -> float:
    return round(x + 1e-9, 2)


@dataclass
class Doc:
    doc_id: str
    doc_type: str
    layout: str
    scanned: bool
    title: str
    header: list[tuple[str, str]] = field(default_factory=list)  # (label, printed value)
    tables: list[tuple[str, list[str], list[list[str]]]] = field(default_factory=list)  # (caption, columns, rows)
    totals: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    issuer: str = ""
    truth: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- builders


class Builder:
    def __init__(self, rng: random.Random):
        self.r = rng

    def person(self) -> str:
        return f"{self.r.choice(FIRST)} {self.r.choice(LAST)}"

    def company(self) -> str:
        return f"{self.r.choice(CO_A)} {self.r.choice(CO_B)} {self.r.choice(CO_SUFFIX)}"

    def address(self) -> str:
        return f"No. {self.r.randint(1, 120)}, {self.r.choice(STREETS)}, {self.r.randint(10000, 98000)} {self.r.choice(CITIES)}"

    def acct(self) -> str:
        return f"XXXX-XXXX-{self.r.randint(1000, 9999)}"

    def reg_no(self, year: int) -> str:
        return f"{year}01{self.r.randint(0, 999999):06d}"

    def d(self, x: date, layout: str) -> str:
        return x.strftime(DATE_FMT[layout]).lstrip("0") if layout != "A" else x.strftime(DATE_FMT[layout])

    # .................................................................. bank statement
    def bank_statement(self, doc_id, layout, inject):
        r, L = self.r, LABELS["bank_statement"][layout]
        end = date(2026, r.randint(1, 10), 28)
        start = end.replace(day=1)
        opening = r2(r.uniform(800, 60000))
        n = r.randint(8, 34)
        days = sorted(r.randint(0, 27) for _ in range(n))
        bal, rows, truth_rows, td, tc = opening, [], [], 0.0, 0.0
        for dd in days:
            when = start + timedelta(days=dd)
            if r.random() < 0.4 or bal < 500:
                amt = r2(r.uniform(50, 9000))
                desc = f"{r.choice(STMT_DESC_IN)} {self.person().upper()}" if r.random() < 0.6 else r.choice(STMT_DESC_IN)
                bal, tc, debit, credit = r2(bal + amt), tc + amt, None, amt
            else:
                amt = r2(min(r.uniform(20, 6000), max(bal - 10, 20)))
                desc = f"{r.choice(STMT_DESC_OUT)} {self.company().upper()}" if r.random() < 0.6 else r.choice(STMT_DESC_OUT)
                bal, td, debit, credit = r2(bal - amt), td + amt, amt, None
            truth_rows.append({"date": when.isoformat(), "description": desc, "debit": debit, "credit": credit, "balance": bal})
        closing, td, tc = bal, r2(td), r2(tc)
        if inject == "running_balance":
            k = r.randrange(1, len(truth_rows) - 1)
            truth_rows[k]["balance"] = r2(truth_rows[k]["balance"] + r.choice([-1, 1]) * r.choice([100, 250, 1000]))
        shown_closing = r2(closing + r.choice([-1, 1]) * r.choice([50, 300, 1200])) if inject == "closing_balance" else closing
        for t in truth_rows:
            rows.append([self.d(date.fromisoformat(t["date"]), layout), t["description"],
                         money(t["debit"]) if t["debit"] else "", money(t["credit"]) if t["credit"] else "", money(t["balance"])])
        bank, holder = r.choice(BANKS), self.person() if r.random() < 0.6 else self.company()
        fields = {"bank_name": bank, "account_holder": holder, "account_number": self.acct(),
                  "statement_period_start": start.isoformat(), "statement_period_end": end.isoformat(), "currency": "MYR",
                  "opening_balance": opening, "closing_balance": shown_closing, "total_debits": td, "total_credits": tc}
        doc = Doc(doc_id, "bank_statement", layout, False, TITLES["bank_statement"][layout], issuer=bank)
        doc.header = [(L["account_holder"], holder), (L["account_number"], fields["account_number"]),
                      (L["statement_period"], f"{self.d(start, layout)} to {self.d(end, layout)}"), ("Currency", "MYR"),
                      (L["opening_balance"], money(opening))]
        doc.tables = [("Transactions", L["cols"], rows)]
        doc.totals = [(L["total_debits"], money(td)), (L["total_credits"], money(tc)), (L["closing_balance"], money(shown_closing))]
        doc.truth = {"fields": fields, "tables": {"transactions": truth_rows}}
        return doc

    # .................................................................. invoice
    def invoice(self, doc_id, layout, inject):
        r, L = self.r, LABELS["invoice"][layout]
        inv_date = date(2026, r.randint(1, 11), r.randint(1, 28))
        due = inv_date + timedelta(days=r.choice([14, 30, 45, 60]))
        lines, truth_lines = [], []
        for desc, lo, hi in r.sample(ITEMS, r.randint(2, 7)):
            qty = r.choice([1, 2, 3, 4, 5, 6, 10, 12, 20, 25, 50])
            price = r2(r.uniform(lo, hi))
            truth_lines.append({"description": desc, "quantity": qty, "unit_price": price, "amount": r2(qty * price)})
        subtotal = r2(sum(x["amount"] for x in truth_lines))
        rate = r.choice([6.0, 8.0])
        tax = r2(subtotal * rate / 100)
        total = r2(subtotal + tax)
        if inject == "line_amount":
            k = r.randrange(len(truth_lines))
            truth_lines[k]["amount"] = r2(truth_lines[k]["amount"] + r.choice([10, 45, 120]))
        if inject == "total":
            total = r2(total + r.choice([-1, 1]) * r.choice([10, 99, 400]))
        for x in truth_lines:
            lines.append([x["description"], str(x["quantity"]), money(x["unit_price"]), money(x["amount"])])
        supplier, customer = self.company(), self.company()
        sreg = self.reg_no(r.randint(1995, 2022))
        prefix = {"A": "INV-", "B": "", "C": "SI/"}[layout]
        inv_no = f"{prefix}{inv_date.year}-{r.randint(100, 99999):05d}"
        fields = {"supplier_name": supplier, "supplier_registration_no": sreg, "invoice_number": inv_no,
                  "invoice_date": inv_date.isoformat(), "due_date": due.isoformat(), "customer_name": customer, "currency": "MYR",
                  "subtotal": subtotal, "tax_rate": rate, "tax_amount": tax, "total_amount": total}
        doc = Doc(doc_id, "invoice", layout, False, TITLES["invoice"][layout], issuer=supplier)
        doc.notes = [f"{supplier}  ({L['supplier_registration_no']}: {sreg})", self.address()]
        doc.header = [(L["invoice_number"], inv_no), (L["invoice_date"], self.d(inv_date, layout)), (L["due_date"], self.d(due, layout)),
                      (L["customer_name"], customer), ("Currency", "MYR")]
        doc.tables = [("", L["cols"], lines)]
        doc.totals = [(L["subtotal"], money(subtotal)), (f"{L['tax']} ({rate:g}%)", money(tax)), (L["total_amount"], money(total))]
        doc.truth = {"fields": fields, "tables": {"line_items": truth_lines}}
        return doc

    # .................................................................. financial statement
    def financial_statement(self, doc_id, layout, inject):
        r, L = self.r, LABELS["financial_statement"][layout]
        year = r.choice([2024, 2025])
        scale = r.choice([1, 10, 100])

        def pl():
            rev = r2(r.uniform(400_000, 9_000_000) * scale / 10)
            cos = r2(rev * r.uniform(0.45, 0.75))
            gp = r2(rev - cos)
            opex = r2(gp * r.uniform(0.3, 0.8))
            pbt = r2(gp - opex)
            tax = r2(pbt * 0.24)
            npf = r2(pbt - tax)
            liab = r2(rev * r.uniform(0.2, 0.9))
            eq = r2(rev * r.uniform(0.2, 0.8))
            return dict(revenue=rev, cost_of_sales=cos, gross_profit=gp, operating_expenses=opex, profit_before_tax=pbt,
                        tax_expense=tax, net_profit=npf, total_liabilities=liab, total_equity=eq, total_assets=r2(liab + eq))

        cur, prior = pl(), pl()
        if inject == "balance_sheet":
            cur["total_assets"] = r2(cur["total_assets"] + r.choice([-1, 1]) * r.choice([1000, 25000, 130000]))
        if inject == "net_profit":
            cur["net_profit"] = r2(cur["net_profit"] + r.choice([-1, 1]) * r.choice([500, 12000, 70000]))
        company = self.company()
        reg = self.reg_no(r.randint(1990, 2020))
        end = date(year, 12, 31)
        fields = {"company_name": company, "registration_no": reg, "period_end": end.isoformat(), "currency": "MYR", **cur}
        pl_keys = ["revenue", "cost_of_sales", "gross_profit", "operating_expenses", "profit_before_tax", "tax_expense", "net_profit"]
        bs_keys = ["total_assets", "total_liabilities", "total_equity"]
        neg = {"cost_of_sales", "operating_expenses", "tax_expense"}

        def fmt(k, v):
            return f"({money(v)})" if k in neg and layout != "B" else money(v)

        cols = ["", f"{year} RM", f"{year - 1} RM"] if layout != "C" else ["Item", f"FY{year} (MYR)", f"FY{year - 1} (MYR)"]
        doc = Doc(doc_id, "financial_statement", layout, False, TITLES["financial_statement"][layout], issuer=company)
        doc.header = [("Company", company), (L["registration_no"], reg),
                      ("Financial year ended", self.d(end, layout)), ("Currency", "Ringgit Malaysia (MYR)")]
        doc.tables = [("Statement of Profit or Loss", cols, [[L[k], fmt(k, cur[k]), fmt(k, prior[k])] for k in pl_keys]),
                      ("Statement of Financial Position", cols, [[L[k], money(cur[k]), money(prior[k])] for k in bs_keys])]
        doc.notes = ["Amounts in brackets are deductions." if layout != "B" else "All amounts in Ringgit Malaysia."]
        doc.truth = {"fields": fields, "tables": {}}
        return doc

    # .................................................................. company registration
    def company_registration(self, doc_id, layout, inject):
        r, L = self.r, LABELS["company_registration"][layout]
        inc = date(r.randint(1998, 2023), r.randint(1, 12), r.randint(1, 28))
        reg = self.reg_no(inc.year if inject != "reg_year" else inc.year + r.choice([-3, -1, 2, 4]))
        company = self.company()
        directors = []
        for i in range(r.randint(1, 4)):
            appointed = inc + timedelta(days=r.choice([0, 0, r.randint(30, 2000)]))
            if inject == "appointment_before_incorporation" and i == 0:
                appointed = inc - timedelta(days=r.randint(20, 400))
            directors.append({"name": self.person().upper(), "id_number": f"XXXXXX-XX-{r.randint(1000, 9999)}",
                              "designation": r.choice(DESIGNATIONS), "appointment_date": appointed.isoformat()})
        ctype = "Private Limited Company (Sdn. Bhd.)" if "Sdn" in company else ("Public Limited Company (Berhad)" if "Berhad" in company else "Sole Proprietorship")
        cap = r2(r.choice([1000, 10000, 50000, 100000, 250000, 500000, 1000000]))
        fields = {"company_name": company, "registration_no": reg, "incorporation_date": inc.isoformat(), "company_type": ctype,
                  "registered_address": self.address(), "business_activity": r.choice(ACTIVITIES), "share_capital": cap}
        doc = Doc(doc_id, "company_registration", layout, False, TITLES["company_registration"][layout], issuer="Registry of Companies (Fictional)")
        doc.header = [(L[k], v if k != "incorporation_date" else self.d(inc, layout)) for k, v in fields.items() if k not in ("share_capital",)]
        doc.header.append((L["share_capital"], f"MYR {money(cap)}"))
        doc.tables = [("Directors", L["cols"], [[d_["name"], d_["id_number"], d_["designation"], self.d(date.fromisoformat(d_["appointment_date"]), layout)] for d_ in directors])]
        doc.notes = ["This extract is issued by a fictional registry for demonstration purposes."]
        doc.truth = {"fields": fields, "tables": {"directors": directors}}
        return doc

    # .................................................................. transaction report
    def transaction_report(self, doc_id, layout, inject):
        r, L = self.r, LABELS["transaction_report"][layout]
        end = date(2026, r.randint(2, 11), r.randint(1, 28))
        start = end - timedelta(days=r.choice([6, 13, 30]))
        n = r.randint(6, 30)
        rows, truth_rows = [], []
        for _ in range(n):
            when = start + timedelta(days=r.randint(0, (end - start).days))
            truth_rows.append({"reference": f"TX{r.randint(10_000_000, 99_999_999)}", "date": when.isoformat(),
                               "channel": r.choice(CHANNELS), "counterparty": self.company().upper() if r.random() < 0.7 else self.person().upper(),
                               "amount": r2(r.uniform(15, 48000)), "status": r.choices(["Successful", "Failed", "Pending"], [0.85, 0.1, 0.05])[0]})
        truth_rows.sort(key=lambda x: x["date"])
        total, count = r2(sum(x["amount"] for x in truth_rows)), len(truth_rows)
        if inject == "total":
            total = r2(total + r.choice([-1, 1]) * r.choice([100, 999, 5000]))
        if inject == "count":
            count += r.choice([-2, -1, 1, 3])
        for x in truth_rows:
            rows.append([x["reference"], self.d(date.fromisoformat(x["date"]), layout), x["channel"], x["counterparty"], money(x["amount"]), x["status"]])
        company, gen = self.company(), end + timedelta(days=r.randint(1, 5))
        fields = {"company_name": company, "account_number": self.acct(), "period_start": start.isoformat(), "period_end": end.isoformat(),
                  "generated_on": gen.isoformat(), "currency": "MYR", "total_count": count, "total_amount": total}
        bank = r.choice(BANKS)
        doc = Doc(doc_id, "transaction_report", layout, False, TITLES["transaction_report"][layout], issuer=bank)
        doc.header = [(L["company_name"], company), (L["account_number"], fields["account_number"]),
                      (L["report_period"], f"{self.d(start, layout)} - {self.d(end, layout)}"), (L["generated_on"], self.d(gen, layout)),
                      ("Currency", "MYR")]
        doc.tables = [("", L["cols"], rows)]
        doc.totals = [(L["total_count"], str(count)), (L["total_amount"], money(total))]
        doc.truth = {"fields": fields, "tables": {"transactions": truth_rows}}
        return doc


# ----------------------------------------------------------------------------- rendering

STY = {
    "title": ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=16, leading=20, spaceAfter=4),
    "issuer": ParagraphStyle("i", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.HexColor("#1f3a5f")),
    "body": ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=13),
    "small": ParagraphStyle("s", fontName="Helvetica", fontSize=7.5, leading=9, textColor=colors.HexColor("#666666")),
    "cap": ParagraphStyle("c", fontName="Helvetica-Bold", fontSize=10.5, leading=14, spaceBefore=8, spaceAfter=3),
    "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=8.5, leading=10.5),
}


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _header(doc: Doc):
    style = HEADER_STYLE[doc.layout]
    if style == "colon":
        return [Paragraph(f"<b>{_esc(k)}:</b> {_esc(v)}", STY["body"]) for k, v in doc.header]
    if style == "kv_table":
        cells = [[Paragraph(f"<b>{_esc(k)}</b>", STY["cell"]), Paragraph(_esc(v), STY["cell"])] for k, v in doc.header]
        rows = [cells[i] + (cells[i + 1] if i + 1 < len(cells) else ["", ""]) for i in range(0, len(cells), 2)]
        t = Table(rows, colWidths=[36 * mm, 52 * mm, 36 * mm, 52 * mm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        return [t]
    # stacked: label above value, three per row
    cells = [Paragraph(f"<font size=7 color='#666666'>{_esc(k.upper())}</font><br/>{_esc(v)}", STY["cell"]) for k, v in doc.header]
    rows = [cells[i:i + 3] + [""] * (3 - len(cells[i:i + 3])) for i in range(0, len(cells), 3)]
    t = Table(rows, colWidths=[59 * mm] * 3)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                           ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#cccccc"))]))
    return [t]


def _table(doc: Doc, cols, rows):
    numeric = {i for i, c in enumerate(cols) if any(w in c.lower() for w in ("debit", "credit", "balance", "amount", "price", "rate",
                                                                               "total", "withdrawal", "deposit", "money", "value", "rm", "myr", "qty", "quantity", "units"))}
    data = [[Paragraph(f"<b>{_esc(c)}</b>", STY["cell"]) for c in cols]]
    for row in rows:
        data.append([Paragraph(_esc(v), STY["cell"]) if i not in numeric else v for i, v in enumerate(row)])
    total_w = 176 * mm
    widths = {5: [22, 74, 26, 26, 28], 4: [80, 20, 36, 40], 6: [26, 24, 26, 50, 28, 22], 3: [96, 40, 40]}.get(len(cols))
    t = Table(data, colWidths=[w * mm for w in widths] if widths else [total_w / len(cols)] * len(cols), repeatRows=1)
    st = [("FONT", (0, 1), (-1, -1), "Helvetica", 8.5), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    st += [("ALIGN", (i, 1), (i, -1), "RIGHT") for i in numeric]
    style = TABLE_STYLE[doc.layout]
    if style == "grid":
        st += [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#8a8a8a")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde6f0"))]
    elif style == "plain":
        st += [("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black), ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.grey)]
    else:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#33475b")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white)]
        st += [("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f0f3f6")) for i in range(2, len(data), 2)]
        data[0] = [Paragraph(f"<font color='white'><b>{_esc(c)}</b></font>", STY["cell"]) for c in cols]
    t.setStyle(TableStyle(st))
    return t


def render_pdf(doc: Doc) -> bytes:
    buf = io.BytesIO()

    def footer(c, d):
        c.saveState()
        c.setFont("Helvetica", 7)
        c.setFillColor(colors.HexColor("#888888"))
        c.drawString(17 * mm, 10 * mm, f"{config.SYNTHETIC_MARK}  ·  {doc.doc_id}")
        c.drawRightString(193 * mm, 10 * mm, f"Page {d.page}")
        c.restoreState()

    pdf = SimpleDocTemplate(buf, pagesize=A4, leftMargin=17 * mm, rightMargin=17 * mm, topMargin=15 * mm, bottomMargin=18 * mm,
                            title=f"{doc.title} {doc.doc_id}", author="BankDoc AI synthetic generator")
    story = [Paragraph(_esc(doc.issuer), STY["issuer"]), Paragraph(_esc(doc.title), STY["title"])]
    story += [Paragraph(_esc(n), STY["small"]) for n in doc.notes[:2] if doc.doc_type == "invoice"]
    story.append(Spacer(1, 4))
    story += _header(doc)
    story.append(Spacer(1, 6))
    for cap, cols, rows in doc.tables:
        if cap:
            story.append(Paragraph(_esc(cap), STY["cap"]))
        story.append(_table(doc, cols, rows))
        story.append(Spacer(1, 6))
    if doc.totals:
        t = Table([[Paragraph(f"<b>{_esc(k)}</b>", STY["cell"]), v] for k, v in doc.totals], colWidths=[60 * mm, 36 * mm], hAlign="RIGHT")
        t.setStyle(TableStyle([("ALIGN", (1, 0), (1, -1), "RIGHT"), ("FONT", (1, 0), (1, -1), "Helvetica-Bold", 9),
                               ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.black)]))
        story.append(t)
    if doc.doc_type != "invoice":
        story += [Spacer(1, 8)] + [Paragraph(_esc(n), STY["small"]) for n in doc.notes]
    pdf.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def scan(pdf_bytes: bytes, rng: random.Random, dpi: int = 150) -> bytes:
    """Rasterise each page, add rotation, blur and noise, and save as an image-only PDF (no text layer)."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    pages = []
    for page in pdfium.PdfDocument(pdf_bytes):
        img = page.render(scale=dpi / 72).to_pil().convert("L")
        img = img.rotate(rng.uniform(-1.2, 1.2), resample=Image.BICUBIC, expand=False, fillcolor=255)
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.7)))
        noise = Image.effect_noise(img.size, rng.uniform(6, 14))
        img = Image.blend(img, noise, 0.08)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=rng.randint(55, 75))
        pages.append(Image.open(io.BytesIO(out.getvalue())))
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=dpi, save_all=True, append_images=pages[1:])
    return buf.getvalue()


# ----------------------------------------------------------------------------- sets

# per doc type: list of (layout, scanned)
DEV_PLAN = [("A", False), ("A", False), ("B", False), ("B", False), ("A", True), ("B", True), ("A", False), ("B", False)]
TEST_PLAN = [("A", False), ("B", False), ("C", False), ("A", False), ("B", False), ("C", False),
             ("A", True), ("B", True), ("C", True), ("C", False), ("A", False), ("B", True)]


def build_set(seed: int, plan, prefix: str, out_dir: Path, inject_rate: float = 0.25) -> list[dict]:
    rng = random.Random(seed)
    b = Builder(rng)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    n = 0
    for dtype in DOC_TYPES:
        for layout, scanned in plan:
            n += 1
            doc_id = f"{prefix}{n:03d}"
            inject = rng.choice(list(INJECTIONS[dtype])) if rng.random() < inject_rate else None
            doc: Doc = getattr(b, dtype)(doc_id, layout, inject)
            doc.scanned = scanned
            pdf = render_pdf(doc)
            if scanned:
                pdf = scan(pdf, rng)
            fname = f"{doc_id}_{dtype}_{layout}{'_scan' if scanned else ''}.pdf"
            (out_dir / fname).write_bytes(pdf)
            manifest.append({"doc_id": doc_id, "file": fname, "doc_type": dtype, "layout": layout, "scanned": scanned,
                             "injected": inject, "expected_failures": INJECTIONS[dtype][inject] if inject else [], **doc.truth})
    (out_dir / "truth.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


SAMPLE_PICKS = {  # one clean digital document per type, one scanned, two with a deliberate error, for the demo
    "bank_statement": 0, "invoice": 0, "financial_statement": 0, "company_registration": 0, "transaction_report": 0,
}


def build_samples(dev: list[dict]) -> None:
    config.SAMPLES_DIR.mkdir(exist_ok=True)
    for f in config.SAMPLES_DIR.glob("*.pdf"):
        f.unlink()
    chosen = []
    for dtype in DOC_TYPES:
        docs = [d for d in dev if d["doc_type"] == dtype]
        clean = next((d for d in docs if not d["scanned"] and not d["injected"]), docs[0])
        chosen.append(clean)
    chosen.append(next(d for d in dev if d["scanned"] and not d["injected"]))
    chosen += [d for d in dev if d["injected"] and not d["scanned"]][:2]
    names = []
    for d in chosen:
        if d["file"] in names:
            continue
        shutil.copy(config.DEV_DIR / d["file"], config.SAMPLES_DIR / d["file"])
        names.append(d["file"])


def main() -> None:
    dev = build_set(config.DEV_SEED, DEV_PLAN, "D", config.DEV_DIR)
    test = build_set(config.TEST_SEED, TEST_PLAN, "T", config.TEST_DIR)
    build_samples(dev)
    for name, m in (("dev", dev), ("test", test)):
        print(f"{name}: {len(m)} documents, {sum(d['scanned'] for d in m)} scanned, {sum(bool(d['injected']) for d in m)} with an injected error")


if __name__ == "__main__":
    main()
