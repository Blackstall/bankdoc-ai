"""Field specifications per document type, and the result models returned by the pipeline."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

FieldKind = Literal["text", "date", "amount", "int", "percent", "id"]

# name -> (kind, required, label for display)
FIELD_SPECS: dict[str, dict[str, tuple[FieldKind, bool, str]]] = {
    "bank_statement": {
        "bank_name": ("text", False, "Bank"),
        "account_holder": ("text", True, "Account holder"),
        "account_number": ("id", True, "Account number"),
        "statement_period_start": ("date", True, "Period start"),
        "statement_period_end": ("date", True, "Period end"),
        "currency": ("text", False, "Currency"),
        "opening_balance": ("amount", True, "Opening balance"),
        "closing_balance": ("amount", True, "Closing balance"),
        "total_debits": ("amount", False, "Total debits"),
        "total_credits": ("amount", False, "Total credits"),
    },
    "invoice": {
        "supplier_name": ("text", True, "Supplier"),
        "supplier_registration_no": ("id", False, "Supplier registration no."),
        "invoice_number": ("id", True, "Invoice number"),
        "invoice_date": ("date", True, "Invoice date"),
        "due_date": ("date", False, "Due date"),
        "customer_name": ("text", True, "Customer"),
        "currency": ("text", False, "Currency"),
        "subtotal": ("amount", True, "Subtotal"),
        "tax_rate": ("percent", False, "Tax rate (%)"),
        "tax_amount": ("amount", False, "Tax amount"),
        "total_amount": ("amount", True, "Total amount"),
    },
    "financial_statement": {
        "company_name": ("text", True, "Company"),
        "registration_no": ("id", False, "Registration no."),
        "period_end": ("date", True, "Financial year end"),
        "currency": ("text", False, "Currency"),
        "revenue": ("amount", True, "Revenue"),
        "cost_of_sales": ("amount", False, "Cost of sales"),
        "gross_profit": ("amount", False, "Gross profit"),
        "operating_expenses": ("amount", False, "Operating expenses"),
        "profit_before_tax": ("amount", True, "Profit before tax"),
        "tax_expense": ("amount", False, "Tax expense"),
        "net_profit": ("amount", True, "Net profit"),
        "total_assets": ("amount", True, "Total assets"),
        "total_liabilities": ("amount", True, "Total liabilities"),
        "total_equity": ("amount", True, "Total equity"),
    },
    "company_registration": {
        "company_name": ("text", True, "Company"),
        "registration_no": ("id", True, "Registration no."),
        "incorporation_date": ("date", True, "Incorporation date"),
        "company_type": ("text", False, "Company type"),
        "registered_address": ("text", False, "Registered address"),
        "business_activity": ("text", False, "Business activity"),
        "share_capital": ("amount", False, "Share capital"),
    },
    "transaction_report": {
        "company_name": ("text", True, "Customer"),
        "account_number": ("id", True, "Account number"),
        "period_start": ("date", True, "Period start"),
        "period_end": ("date", True, "Period end"),
        "generated_on": ("date", False, "Generated on"),
        "currency": ("text", False, "Currency"),
        "total_count": ("int", True, "Number of transactions"),
        "total_amount": ("amount", True, "Total amount"),
    },
}

TABLE_SPECS: dict[str, dict[str, list[str]]] = {
    "bank_statement": {"transactions": ["date", "description", "debit", "credit", "balance"]},
    "invoice": {"line_items": ["description", "quantity", "unit_price", "amount"]},
    "financial_statement": {},
    "company_registration": {"directors": ["name", "id_number", "designation", "appointment_date"]},
    "transaction_report": {"transactions": ["reference", "date", "channel", "counterparty", "amount", "status"]},
}

DOC_LABELS = {
    "bank_statement": "Bank statement",
    "invoice": "Invoice",
    "financial_statement": "Financial statement",
    "company_registration": "Company registration",
    "transaction_report": "Transaction report",
    "unknown": "Unknown",
}


class FieldValue(BaseModel):
    value: Any = None
    raw: str | None = None
    confidence: float = 0.0
    source: str = ""  # e.g. "label 'Invoice No.'", "table row 'Revenue'", "corrected by reviewer"
    status: Literal["ok", "review", "missing", "corrected"] = "missing"
    note: str = ""


class Classification(BaseModel):
    doc_type: str
    confidence: float
    scores: dict[str, float] = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list)


class CheckResult(BaseModel):
    id: str
    status: Literal["pass", "fail", "skipped"]
    message: str
    fields: list[str] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    doc_id: str
    filename: str
    engine: str
    pages: int
    ocr_pages: int
    classification: Classification
    fields: dict[str, FieldValue]
    tables: dict[str, list[dict]]
    raw_tables: list[dict] = Field(default_factory=list)  # every table the engine found, as {"page", "columns", "rows"}
    validation: list[CheckResult]
    timings_ms: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    assist: dict = Field(default_factory=dict)  # LLM schema-mapping step: what was asked, what was mapped

    @property
    def needs_review(self) -> bool:
        return any(c.status == "fail" for c in self.validation) or any(f.status in ("review", "missing") for f in self.fields.values())
