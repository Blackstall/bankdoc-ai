"""LLM-assisted schema mapping for layouts the built-in vocabulary does not know.

The model never writes a value. It is shown the short label-like snippets found in the document and asked which
snippet is the label for each missing field or table column (or none). The JSON schema restricts every answer to
one of those snippets or null. The chosen labels are then added to the vocabulary for this document only, and the
normal extraction code reads the values from the page. Values found this way are marked for review.

Providers: a local Ollama model (default llama3.2:3b) or any OpenAI-compatible API. Without either, this step is
skipped and the document goes to review with the fields that rules could not find.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from functools import lru_cache

import httpx

from bankdoc.extract import (
    COLUMN_LABELS,
    FS_ROWS,
    build_vocab,
    label_match,
    merge_wrapped,
    norm,
    parse_amount,
    parse_date,
)
from bankdoc.layout import ParsedDocument
from bankdoc.schemas import DOC_LABELS, FIELD_SPECS, TABLE_SPECS

log = logging.getLogger("bankdoc.llm")

PROVIDER = os.environ.get("LLM_PROVIDER", "auto").lower()
OLLAMA_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
OPENAI_URL = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "90"))

HINTS = {
    "statement_period": "the label of the statement's date range (from ... to ...)",
    "report_period": "the label of the report's date range",
    "tax": "the label of the tax amount line (it may include a percentage)",
    "opening_balance": "balance at the start of the statement",
    "closing_balance": "balance at the end of the statement",
    "total_debits": "sum of money out / withdrawals",
    "total_credits": "sum of money in / deposits",
    "subtotal": "amount before tax",
    "total_amount": "final amount payable (after tax)",
    "customer_name": "who the invoice is billed to",
    "supplier_registration_no": "the supplier's company registration number",
    "registration_no": "company registration number",
    "total_count": "number of transactions listed",
    "total_amount@transaction_report": "total value of the listed transactions",
    "company_name@transaction_report": "the customer / account name the report is for",
    "account_holder": "name of the account holder",
    "share_capital": "issued or paid-up share capital",
    "period_end@financial_statement": "the label of the financial year end date",
    "revenue": "revenue / turnover / sales (the top line of the income statement)",
    "account_number": "the account number label",
    "invoice_date": "the date the invoice was issued",
    "generated_on": "the date the report was generated or printed",
}
COLUMN_HINTS = {
    "debit": "money out / withdrawal column", "credit": "money in / deposit column", "balance": "running balance column",
    "description": "transaction or item description column", "date": "date column", "quantity": "quantity / units column",
    "unit_price": "price per unit column", "amount": "amount / line total / value column", "reference": "transaction reference / ID column",
    "channel": "channel column (online, branch, ATM...)", "counterparty": "counterparty / beneficiary / party column",
    "status": "status / result column", "name": "director or officer name column", "id_number": "identity number column",
    "designation": "position / role column", "appointment_date": "appointment / effective date column",
}


@lru_cache(maxsize=1)
def provider() -> tuple[str, str] | None:
    """(kind, model) of the configured LLM, or None."""
    if PROVIDER == "none":
        return None
    if PROVIDER in ("openai", "auto") and os.environ.get("OPENAI_API_KEY"):
        return ("openai", OPENAI_MODEL)
    if PROVIDER in ("ollama", "auto"):
        try:
            tags = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=2).json()
            if any(m.get("name", "").startswith(OLLAMA_MODEL) for m in tags.get("models", [])):
                return ("ollama", OLLAMA_MODEL)
        except (httpx.HTTPError, ValueError):
            pass
    return None


def describe() -> str:
    p = provider()
    return f"{p[0]}:{p[1]}" if p else "none"


def chat_json(system: str, user: str, schema: dict) -> dict:
    p = provider()
    if p is None:
        raise RuntimeError("no LLM configured")
    if p[0] == "ollama":
        r = httpx.post(f"{OLLAMA_URL}/api/chat", timeout=TIMEOUT, json={
            "model": p[1], "stream": False, "format": schema, "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])
    r = httpx.post(f"{OPENAI_URL}/chat/completions", timeout=TIMEOUT, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, json={
        "model": p[1], "temperature": 0,
        "response_format": {"type": "json_schema", "json_schema": {"name": "mapping", "schema": schema, "strict": False}},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])


# ----------------------------------------------------------------------------- snippets


NAME_RE = re.compile(r"\b(sdn\.? ?bhd|berhad|bhd\b|enterprise|plt\b)|\bbank$", re.I)  # company and bank names are values


def label_snippets(parsed: ParsedDocument, limit: int = 90, row_labels: bool = False) -> list[tuple[str, str]]:
    """Short text pieces that could be labels or column headers, each with the text printed next to it.

    Values are left out as candidates but shown as context, which is what lets a small model tell the label
    "Customer" apart from the value "Gemilang Trading Sdn. Bhd.". Left out: dates and amounts, company/bank names,
    table body rows, and any text printed as the value of a label on a key/value line.
    `row_labels` keeps the first cell of amount rows (financial statements are label + amounts per row).
    """
    lines = merge_wrapped(parsed.lines)

    def is_value(t: str) -> bool:
        return bool(parse_date(t)) or parse_amount(t) is not None

    def is_row(ln) -> bool:  # table body rows (two or more values) are data, not labels
        return sum(is_value(x.text) for x in ln.segments) >= 2

    rows = [is_row(ln) for ln in lines]
    pairs: list[tuple[str, str, bool]] = []  # (text, context, on a key/value line)
    for li, ln in enumerate(lines):
        wrapped_in_table = len(ln.segments) == 1 and 0 < li < len(lines) - 1 and rows[li - 1] and rows[li + 1]
        if wrapped_in_table or (rows[li] and not row_labels):
            continue
        segs = ln.segments[:1] if rows[li] else ln.segments
        kv_line = len(ln.segments) <= 2 or any(is_value(x.text) for x in ln.segments)
        for si, s in enumerate(segs):
            same_line = True
            if ":" in s.text:
                t, ctx = s.text.split(":", 1)
            else:
                t = s.text
                ctx = ln.segments[si + 1].text if si + 1 < len(ln.segments) else ""
                if not ctx and li + 1 < len(lines):
                    under = [o for o in lines[li + 1].segments if o.x0 < s.x1 and o.x1 > s.x0]
                    ctx, same_line = (under[0].text if under else ""), False
            pairs.append((re.sub(r"\s+", " ", t).strip(" :"), re.sub(r"\s+", " ", ctx).strip(), kv_line and same_line))
    def plausible(t: str) -> bool:
        n = norm(t)
        return not (len(n) < 3 or len(t) > 45 or len(t.split()) > 6 or not re.search(r"[A-Za-z]{2}", t) or is_value(t)
                    or NAME_RE.search(t) or "synthetic document" in n or re.fullmatch(r"page \d+", n))

    # text printed right after a plausible label on a key/value line is that label's value
    values = {norm(c) for t, c, kv in pairs if kv and c and plausible(t)}
    seen, out = set(), []
    for t, ctx, _kv in pairs:
        n = norm(t)
        if n in seen or n in values or not plausible(t):
            continue
        seen.add(n)
        out.append((t, ctx[:40]))
        if len(out) >= limit:
            break
    return out


def _targets(doc_type: str, fields: dict, tables: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Fields and columns that rules did not find, with a short description for the model."""
    vocab_fields = build_vocab(doc_type).fields
    want: dict[str, str] = {}
    specs = FIELD_SPECS[doc_type]
    for f, (_kind, _req, label) in specs.items():
        if fields.get(f) is None or fields[f].value is None:
            if f in ("statement_period_start", "statement_period_end"):
                want["statement_period"] = HINTS["statement_period"]
            elif f in ("period_start", "period_end") and doc_type == "transaction_report":
                want["report_period"] = HINTS["report_period"]
            elif f in ("tax_amount", "tax_rate"):
                want["tax"] = HINTS["tax"]
            elif f in vocab_fields or (doc_type == "financial_statement" and f in FS_ROWS):
                want[f] = HINTS.get(f"{f}@{doc_type}") or HINTS.get(f) or label
    cols: dict[str, str] = {}
    for tname in TABLE_SPECS.get(doc_type, {}):
        if not tables.get(tname):
            key = f"{tname}@{doc_type}" if f"{tname}@{doc_type}" in COLUMN_LABELS else tname
            for c in COLUMN_LABELS[key]:
                cols[f"{key}|{c}"] = COLUMN_HINTS.get(c, c)
    return want, cols



SYSTEM = (
    "You map the labels printed in a financial document to fields of a data schema. You are given a list of text "
    "snippets copied from the document. For each schema field, answer with the snippet that is the LABEL (the caption "
    "or column heading) for that field, copied exactly from the list, or null if no snippet is its label. A label is "
    "followed by its value: answer \"Invoice No.\" for an invoice-number field, never the number itself, and never a "
    "company name, person name or date. Use each snippet for at most one field. Prefer null over a guess."
)


def _ask(doc_type: str, want: dict[str, str], cols: dict[str, str], snippets: list[str]) -> tuple[dict, float]:
    """One constrained question: for each field/column, which snippet is its label (or null)."""
    opt = {"anyOf": [{"type": "string", "enum": snippets}, {"type": "null"}]}
    props = {**{f"field:{k}": opt for k in want}, **{f"column:{k}": opt for k in cols}}
    schema = {"type": "object", "properties": props, "required": list(props)}
    lines = "\n".join(f"- field:{k}: {v}" for k, v in want.items())
    lines += "\n" + "\n".join(f"- column:{k.split('|')[1]} (table {k.split('|')[0].split('@')[0]}): {v}" for k, v in cols.items())
    user = (f"Document type: {DOC_LABELS[doc_type]}\n\nSchema fields to find:\n{lines}\n\n"
            "Text snippets from the document (in reading order):\n" + "\n".join(f"- {s}" for s in snippets))
    t0 = time.perf_counter()
    raw = chat_json(SYSTEM, user, schema)
    return raw, (time.perf_counter() - t0) * 1000


def _fits(kind: str, ctx: str, labels: set[str]) -> bool:
    """The text printed next to a chosen label must look like a value of the field's kind."""
    if not ctx or norm(ctx) in labels:
        return False  # a label is followed by its value, not by nothing or another label
    if kind == "date":
        return bool(parse_date(ctx)) or bool(re.search(r"\d{1,2}[/ -]\w+[/ -]\d{2,4}", ctx))
    if kind in ("amount", "percent"):
        return parse_amount(ctx.replace("MYR", "").replace("RM", "")) is not None
    if kind in ("id", "int"):
        return bool(re.search(r"\d", ctx))
    return True


def map_labels(doc_type: str, parsed: ParsedDocument, fields: dict, tables: dict, builtin: bool = True) -> dict:
    """Ask the LLM for labels of missing fields/columns. Returns {"fields": {...}, "columns": {...}, "meta": {...}}."""
    want, cols = _targets(doc_type, fields, tables)
    if not want and not cols:
        return {}
    pairs = label_snippets(parsed, row_labels=not TABLE_SPECS.get(doc_type))
    if not pairs:
        return {}
    if builtin:  # labels the rules already know are not candidates for a missing field
        known = build_vocab(doc_type).all_labels
        pairs = [p for p in pairs if not label_match(p[0], known)] or pairs
    ctx_of = dict(pairs)
    labels = {norm(t) for t, _c in pairs}
    raw, ms = _ask(doc_type, want, cols, [t for t, _c in pairs])
    values = {norm(str(f.value)) for f in fields.values() if getattr(f, "value", None) is not None}
    specs = FIELD_SPECS[doc_type]
    kind_of = {"statement_period": "date", "report_period": "date", "tax": "amount"}
    chosen = {}
    for k, v in raw.items():
        if not (isinstance(v, str) and v in ctx_of) or norm(v) in values:
            continue
        kind, name = k.split(":", 1)
        if kind == "field" and not _fits(kind_of.get(name) or specs.get(name, ("text",))[0], ctx_of[v], labels):
            continue
        chosen[k] = v
    counts: dict[str, int] = {}
    for v in chosen.values():
        counts[v] = counts.get(v, 0) + 1
    chosen = {k: v for k, v in chosen.items() if counts[v] == 1}  # a snippet used for two fields is ambiguous: drop it
    out = {"fields": {}, "columns": {}, "meta": {"model": describe(), "latency_ms": round(ms, 1), "asked": len(want) + len(cols),
                                                   "answered": len(chosen), "snippets": len(pairs)}}
    for k, v in chosen.items():
        kind, name = k.split(":", 1)
        if kind == "field":
            out["fields"][name] = v
        else:
            key, col = name.split("|")
            out["columns"].setdefault(key, {})[col] = v
    return out


def classify_type(parsed: ParsedDocument) -> str | None:
    """Fallback when keyword classification finds nothing."""
    types = list(FIELD_SPECS) + ["unknown"]
    schema = {"type": "object", "properties": {"doc_type": {"type": "string", "enum": types}}, "required": ["doc_type"]}
    text = "\n".join(ln.text for ln in parsed.lines[:40])[:3000]
    desc = "; ".join(f"{k} = {DOC_LABELS[k]}" for k in types)
    raw = chat_json("Classify the financial document. Answer with one of the given types.", f"Types: {desc}\n\nDocument text:\n{text}", schema)
    v = raw.get("doc_type")
    return v if v in FIELD_SPECS else None
