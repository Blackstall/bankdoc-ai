"""Structured extraction from positional lines (and engine tables).

Fields are found by label: a known label followed by its value on the same line ("Label: value" or the next
segment), or directly below it. Tables are found by a header row whose cells match known column names; rows are
assigned to columns by horizontal position. Label and column wording comes from the development layouts only.

Every value records where it came from and a confidence, so a reviewer can see why it was chosen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from bankdoc.layout import Line, ParsedDocument, RawTable, Segment
from bankdoc.schemas import FIELD_SPECS, TABLE_SPECS, FieldValue

# ----------------------------------------------------------------------------- vocabulary (dev layouts A and B + generic)

FIELD_LABELS: dict[str, dict[str, list[str]]] = {
    "bank_statement": {
        "account_holder": ["account holder", "customer name", "name"],
        "account_number": ["account number", "account no"],
        "statement_period": ["statement period", "period"],
        "currency": ["currency"],
        "opening_balance": ["opening balance", "balance brought forward", "balance b/f"],
        "closing_balance": ["closing balance", "balance carried forward", "balance c/f"],
        "total_debits": ["total debits", "total withdrawals"],
        "total_credits": ["total credits", "total deposits"],
    },
    "invoice": {
        "invoice_number": ["invoice no", "invoice number", "invoice #"],
        "invoice_date": ["invoice date", "date of issue", "date"],
        "due_date": ["due date", "payment due"],
        "customer_name": ["bill to", "customer", "sold to"],
        "currency": ["currency"],
        "subtotal": ["subtotal", "sub-total", "sub total"],
        "tax": ["sst", "service tax", "sales tax", "tax"],
        "total_amount": ["total amount due", "grand total", "amount due", "total"],
    },
    "financial_statement": {
        "company_name": ["company"],
        "registration_no": ["company no", "registration no"],
        "period_end": ["financial year ended", "year ended"],
        "currency": ["currency"],
    },
    "company_registration": {
        "company_name": ["company name", "name of company"],
        "registration_no": ["registration no", "company registration number"],
        "incorporation_date": ["date of incorporation", "incorporated on"],
        "company_type": ["company type", "type"],
        "registered_address": ["registered address", "address of registered office"],
        "business_activity": ["nature of business", "principal activity"],
        "share_capital": ["issued share capital", "paid-up capital"],
    },
    "transaction_report": {
        "company_name": ["customer", "client"],
        "account_number": ["account number", "account"],
        "report_period": ["reporting period", "period covered"],
        "generated_on": ["generated on", "report date"],
        "currency": ["currency"],
        "total_count": ["number of transactions", "transaction count"],
        "total_amount": ["total amount", "total value"],
    },
}

FS_ROWS = {
    "revenue": ["revenue", "turnover"],
    "cost_of_sales": ["cost of sales", "cost of goods sold"],
    "gross_profit": ["gross profit"],
    "operating_expenses": ["operating expenses", "administrative and other expenses"],
    "profit_before_tax": ["profit before tax", "profit before taxation"],
    "tax_expense": ["income tax expense", "taxation", "tax expense"],
    "net_profit": ["profit for the year", "net profit for the financial year", "net profit"],
    "total_assets": ["total assets"],
    "total_liabilities": ["total liabilities"],
    "total_equity": ["total equity"],
}

COLUMN_LABELS: dict[str, dict[str, list[str]]] = {
    "transactions@bank_statement": {"date": ["date", "txn date"], "description": ["description", "particulars"],
                                    "debit": ["debit", "withdrawal"], "credit": ["credit", "deposit"], "balance": ["balance"]},
    "line_items": {"description": ["description", "item"], "quantity": ["qty", "quantity"], "unit_price": ["unit price", "rate"],
                   "amount": ["amount", "line total"]},
    "directors": {"name": ["name", "director name"], "id_number": ["id no", "identification"], "designation": ["designation", "position"],
                  "appointment_date": ["date appointed", "appointment date"]},
    "transactions@transaction_report": {"reference": ["reference", "ref no"], "date": ["date", "value date"], "channel": ["channel"],
                                        "counterparty": ["counterparty", "beneficiary / payer"], "amount": ["amount"], "status": ["status"]},
}
COLUMN_KINDS = {"date": "date", "appointment_date": "date", "debit": "amount", "credit": "amount", "balance": "signed", "id_number": "id",
                "quantity": "int", "unit_price": "amount", "amount": "amount"}
ANCHOR = {"transactions@bank_statement": "date", "line_items": "amount", "directors": "name", "transactions@transaction_report": "reference"}
TEXT_COLS = {"description", "counterparty", "name"}

# ----------------------------------------------------------------------------- normalisers

DATE_FORMATS = ["%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d-%b-%Y", "%b %d, %Y", "%B %d, %Y"]
AMOUNT_RE = re.compile(r"\(?-?\s*(?:RM|MYR)?\s*-?\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})\)?|\(?-?\d+\.\d{2}\)?")


def norm(s: str) -> str:
    s = s.lower().replace("’", "'").strip()
    s = re.sub(r"[^a-z0-9%/#&' -]+", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -")


def parse_date(s: str | None) -> str | None:
    if not s:
        return None
    s = re.sub(r"\s+", " ", s.strip().strip(".,"))
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            continue
    m = re.search(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2} [A-Za-z]{3,9} \d{4}|\d{4}-\d{2}-\d{2}", s)
    return parse_date(m.group(0)) if m and m.group(0) != s else None


def parse_amount(s: str | None) -> float | None:
    if not s:
        return None
    m = AMOUNT_RE.search(s.replace("O", "0") if re.search(r"\d", s) else s)
    if not m:
        return None
    raw = m.group(0)
    neg = raw.strip().startswith("(") and raw.strip().endswith(")") or "-" in raw
    v = float(re.sub(r"[^\d.]", "", raw.replace(" ", "")))
    return -v if neg else v


def parse_int(s: str | None) -> int | None:
    m = re.search(r"\d[\d,]*", s or "")
    return int(m.group(0).replace(",", "")) if m else None


def parse_period(s: str | None) -> tuple[str | None, str | None]:
    if not s:
        return None, None
    parts = re.split(r"\s+(?:to|until|-|–)\s+", s.strip(), maxsplit=1)
    return (parse_date(parts[0]), parse_date(parts[1])) if len(parts) == 2 else (None, None)


def label_match(text: str, synonyms: list[str]) -> tuple[int, str, str] | None:
    """Return (priority, label, remainder) if text starts with one of the synonyms (longest first)."""
    t = norm(text)
    for i, syn in sorted(enumerate(synonyms), key=lambda x: -len(x[1])):
        if not syn:
            continue
        if t == syn or (t.startswith(syn) and not t[len(syn):len(syn) + 1].isalnum()):
            rest = text.split(":", 1)[1].strip() if ":" in text else ""
            return i, syn, rest
    return None


# ----------------------------------------------------------------------------- key/value candidates


@dataclass
class Cand:
    value: str
    conf: float
    source: str
    priority: int
    order: int
    label_text: str


@dataclass
class Vocab:
    """Label and column wording used for one document: the built-in vocabulary, plus any labels an LLM mapped for
    this document (see bankdoc/llm_map.py). Mapped labels are tracked so their values are marked for review."""

    fields: dict[str, list[str]]
    columns: dict[str, dict[str, list[str]]]
    fs_rows: dict[str, list[str]]
    mapped: set[str]

    @property
    def all_labels(self) -> list[str]:
        return [x for syns in self.fields.values() for x in syns] + [x for syns in self.fs_rows.values() for x in syns]


def build_vocab(doc_type: str, extra: dict | None = None) -> Vocab:
    extra = extra or {}
    fields = {k: list(v) for k, v in FIELD_LABELS.get(doc_type, {}).items()}
    fs = {k: list(v) for k, v in FS_ROWS.items()} if doc_type == "financial_statement" else {}
    cols = {k: {c: list(v) for c, v in d.items()} for k, d in COLUMN_LABELS.items()}
    mapped = set()
    for f, lab in (extra.get("fields") or {}).items():
        n = norm(lab)
        if n and len(n) > 1:
            target = fs if f in FS_ROWS and doc_type == "financial_statement" else fields
            target.setdefault(f, []).append(n)
            mapped.add(n)
    for key, d in (extra.get("columns") or {}).items():
        for c, lab in d.items():
            n = norm(lab)
            if n and key in cols and c in cols[key]:
                cols[key][c].append(n)
                mapped.add(n)
    return Vocab(fields, cols, fs, mapped)


def _all_labels(doc_type: str) -> list[str]:
    return build_vocab(doc_type).all_labels


ALL_LABELS = sorted({s for d in FIELD_LABELS.values() for syns in d.values() for s in syns} | {s for syns in FS_ROWS.values() for s in syns})


def merge_wrapped(lines: list[Line], labels: list[str] | None = None) -> list[Line]:
    """Join text that wraps inside a cell ("Balance Brought" / "Forward"): a line whose every segment starts at the
    same x as a segment of the line just above (and less than a normal line-height below it) is a continuation."""
    out: list[Line] = []
    for ln in lines:
        prev = out[-1] if out else None
        if (prev is not None and prev.page == ln.page and 0 < ln.top - prev.top <= 12.5 and ln.segments
                and not any(label_match(s.text, labels or ALL_LABELS) for s in ln.segments)
                and all(any(abs(s.x0 - p.x0) <= 3 for p in prev.segments) for s in ln.segments)):
            segs = [Segment(p.text, p.x0, p.x1, p.conf) for p in prev.segments]
            for s in ln.segments:
                p = next(p for p in segs if abs(s.x0 - p.x0) <= 3)
                p.text, p.x1, p.conf = f"{p.text} {s.text}", max(p.x1, s.x1), min(p.conf, s.conf)
            out[-1] = Line(prev.page, prev.top, ln.bottom, segs)
        else:
            out.append(ln)
    return out


def kv_candidates(lines: list[Line], doc_type: str, vocab: Vocab | None = None) -> dict[str, list[Cand]]:
    """For every segment that starts with a known label, propose values in order of preference: text after a colon,
    the next cell on the line, the text after the label in the same cell, and the cell directly below."""
    vocab = vocab or build_vocab(doc_type)
    labels = vocab.fields
    every = vocab.all_labels
    lines = merge_wrapped(lines, every)
    out: dict[str, list[Cand]] = {}
    order = 0
    for li, line in enumerate(lines):
        segs = line.segments
        for si, seg in enumerate(segs):
            for fname, syns in labels.items():
                m = label_match(seg.text, syns)
                if not m:
                    continue
                prio, syn, rest = m
                exact = norm(seg.text).rstrip(":") == syn
                nxt = segs[si + 1] if si + 1 < len(segs) else None
                options = []
                if rest:
                    options.append((rest, seg.conf, f"label '{syn}' (same cell)"))
                if nxt is not None and not label_match(nxt.text, every):
                    options.append((nxt.text, min(seg.conf, nxt.conf), f"label '{seg.text.strip().rstrip(':')}' (next cell)"))
                if not exact and not rest:
                    lm = re.match(r"^\W*" + r"\W*".join(re.escape(w) for w in syn.split()) + r"\W*", seg.text, re.I)
                    after = seg.text[lm.end():] if lm else ""
                    if after and not re.fullmatch(r"\(?\d+(\.\d+)?%\)?", after.strip()):
                        options.append((after, seg.conf, f"label '{syn}' (same cell)"))
                if exact and (nxt is None or label_match(nxt.text, every)):
                    below = _below(lines, li, seg)
                    if below is not None:
                        options.append((below.text, min(seg.conf, below.conf), f"label '{syn}' (below)"))
                for value, conf, how in options:
                    order += 1
                    out.setdefault(fname, []).append(Cand(value.strip(), conf, how, prio, order, seg.text))
                break
    return out


def _below(lines: list[Line], li: int, seg: Segment) -> Segment | None:
    for nxt in lines[li + 1:li + 3]:
        if nxt.page != lines[li].page or nxt.top - lines[li].bottom > 18:
            return None
        for s in nxt.segments:
            if min(s.x1, seg.x1 + 40) - max(s.x0, seg.x0) > 0:
                return s
    return None


# ----------------------------------------------------------------------------- tables (positional)


def _col_match(text: str, cols: dict[str, list[str]]) -> str | None:
    t = norm(text)
    for name, syns in cols.items():
        if t in syns:
            return name
    for name, syns in cols.items():
        if any(re.search(rf"\b{re.escape(s)}\b", t) for s in syns):
            return name
    squashed = t.replace(" ", "")  # header text wrapped inside its cell: "Identificati on"
    for name, syns in cols.items():
        if squashed in [x.replace(" ", "") for x in syns]:
            return name
    return None


def _header_variants(lines: list[Line], i: int) -> list[Line]:
    """The line itself, plus a version that absorbs header cells wrapped onto the lines just above or below."""
    out = [lines[i]]
    near = [ln for ln in lines[max(0, i - 2):i + 3] if ln is not lines[i] and ln.page == lines[i].page and abs(ln.top - lines[i].top) <= 12]
    if near:
        segs = sorted([Segment(s.text, s.x0, s.x1, s.conf) for s in lines[i].segments] + [Segment(s.text, s.x0, s.x1, s.conf) for ln in near for s in ln.segments], key=lambda s: s.x0)
        merged: list[Segment] = []
        for s in segs:
            if merged and s.x0 < merged[-1].x1 - 2:  # overlapping in x: the same cell, wrapped
                m = merged[-1]
                joined = m.text + s.text if m.text[-1:].isalpha() and s.text[:1].islower() else f"{m.text} {s.text}"
                m.text, m.x1 = joined, max(m.x1, s.x1)
            else:
                merged.append(s)
        out.append(Line(lines[i].page, min(ln.top for ln in near + [lines[i]]), max(ln.bottom for ln in near + [lines[i]]), merged))
    return out


def find_header(lines: list[Line], cols: dict[str, list[str]], start: int = 0) -> tuple[int, list[tuple[str, Segment]]] | None:
    need = max(3, int(0.6 * len(cols)))

    def best_at(i):
        best = None
        for cand in _header_variants(lines, i):
            mapped = [(c, s) for s in cand.segments if (c := _col_match(s.text, cols))]
            names = [c for c, _ in mapped]
            if len(set(names)) >= need and len(set(names)) == len(names) and (best is None or len(mapped) > len(best)):
                best = mapped
        return best

    for i in range(start, len(lines)):
        if best_at(i):
            # the header may be split over neighbouring lines: take the line where the most columns are recognised
            options = [(j, b) for j in range(i, min(len(lines), i + 3)) if lines[j].page == lines[i].page and (b := best_at(j))]
            j, best = max(options, key=lambda o: (len(o[1]), -o[0]))
            last = max(k for k in range(j, min(len(lines), j + 3)) if lines[k].page == lines[j].page and abs(lines[k].top - lines[j].top) <= 10)
            return last, best
    return None


def _is_header(line: Line, cols) -> bool:
    names = [c for s in line.segments if (c := _col_match(s.text, cols))]
    return len(set(names)) >= max(3, int(0.6 * len(cols))) - 1 and len(names) >= 2


def _cell(kind: str, text: str):
    if kind == "date":
        return parse_date(text)
    if kind == "amount":
        v = parse_amount(text)
        return abs(v) if v is not None else None
    if kind == "signed":
        return parse_amount(text)
    if kind == "int":
        return parse_int(text)
    if kind == "id":
        return re.sub(r"\s+", "", text).upper() or None
    return re.sub(r"\s+", " ", text).strip() or None


def positional_table(lines: list[Line], key: str, doc_type: str, vocab: Vocab | None = None) -> list[dict]:
    vocab = vocab or build_vocab(doc_type)
    cols = vocab.columns[key]
    found = find_header(lines, cols)
    if not found:
        return []
    hi, header = found
    header.sort(key=lambda h: h[1].x0)
    bands = [(name, seg.x0 - 6, (header[k + 1][1].x0 - 6) if k + 1 < len(header) else 10_000) for k, (name, seg) in enumerate(header)]
    stop_labels = vocab.all_labels
    anchor = ANCHOR[key]
    if anchor not in {name for name, _, _ in bands}:
        return []  # without the anchor column, rows cannot be told apart from wrapped text
    rows, loose = [], []  # loose: text-only lines to attach to the nearest row
    for line in lines[hi + 1:]:
        txt = norm(line.text)
        if "synthetic document" in txt or re.fullmatch(r"page \d+", txt):
            continue
        if _is_header(line, cols):
            continue  # header repeated on a new page
        if line.segments and label_match(line.segments[0].text, stop_labels) and rows:
            break  # totals or another labelled block after the table
        cells = {name: [] for name, _, _ in bands}
        for s in _split_across_bands(line.segments, bands):
            for name, x0, x1 in bands:
                if x0 <= s.xc < x1:
                    cells[name].append(s.text)
                    break
        anchor_val = _cell(COLUMN_KINDS.get(anchor, "text"), " ".join(cells[anchor]))
        numeric = any(_cell("amount", " ".join(v)) is not None for k, v in cells.items() if COLUMN_KINDS.get(k) == "amount")
        if anchor_val is not None and (anchor in TEXT_COLS and len(line.segments) >= 2 or anchor not in TEXT_COLS or numeric):
            rows.append({"_y": (line.top + line.bottom) / 2, "_page": line.page, "_conf": line.conf, **{k: [" ".join(v)] if v else [] for k, v in cells.items()}})
        else:
            loose.append(((line.top + line.bottom) / 2, line.page, cells))
        if not rows and len(loose) > 3:
            return []
    for y, page, cells in loose:  # wrapped text belongs to the nearest row on the same page
        near = min((r for r in rows if r["_page"] == page), key=lambda r: abs(r["_y"] - y), default=None)
        if near is None or abs(near["_y"] - y) > 14:
            continue
        for k, v in cells.items():
            if not v:
                continue
            if COLUMN_KINDS.get(k, "text") in ("text", "id"):  # wrapped text: join in reading order
                (near[k].insert(0, " ".join(v)) if y < near["_y"] else near[k].append(" ".join(v)))
            elif not near[k]:  # a value printed slightly above or below its row (vertically centred cells, scans)
                near[k].append(" ".join(v))
    out = []
    for r in rows:
        rec = {k: _cell(COLUMN_KINDS.get(k, "text"), " ".join(r.get(k, []))) for k in cols}
        rec["_conf"] = r["_conf"]
        out.append(rec)
    return out


def _split_across_bands(segs: list[Segment], bands) -> list[Segment]:
    """OCR sometimes returns two neighbouring cells as one box ("1,548.68 Successful"). Split a segment that crosses
    a column boundary at the word gap closest to the boundary, estimating positions from character offsets."""
    out = []
    for s in segs:
        inner = [x0 + 6 for _, x0, _ in bands if s.x0 + 4 < x0 + 6 < s.x1 - 4]
        gaps = [m.start() for m in re.finditer(r" ", s.text)]
        if not inner or not gaps:
            out.append(s)
            continue
        width, n = s.x1 - s.x0, len(s.text)
        cuts = sorted({min(gaps, key=lambda g: abs(s.x0 + width * g / n - b)) for b in inner})
        start = 0
        for c in cuts + [n]:
            piece = s.text[start:c].strip()
            if piece:
                out.append(Segment(piece, s.x0 + width * start / n, s.x0 + width * c / n, s.conf))
            start = c + 1
    return out


def _band_text(line: Line, bands, name) -> str:
    for n, x0, x1 in bands:
        if n == name:
            return " ".join(s.text for s in line.segments if x0 <= s.xc < x1)
    return ""


def engine_table(tables: list[RawTable], key: str, stop_labels: list[str] | None = None, cols: dict | None = None) -> list[dict]:
    """Use a table from the engine (Docling) when its header maps to the schema."""
    cols = cols or COLUMN_LABELS[key]
    out: list[dict] = []
    for t in tables:  # a table that continues over several pages arrives as several tables with the same header
        mapping = {i: c for i, h in enumerate(t.columns) if (c := _col_match(str(h), cols))}
        if len(set(mapping.values())) < max(3, int(0.6 * len(cols))) or len(set(mapping.values())) != len(mapping):
            continue
        for row in t.rows:
            if stop_labels and any(c.strip() and label_match(c, stop_labels) for c in row[:2]):
                continue  # a totals line the engine kept inside the table
            rec = {c: _cell(COLUMN_KINDS.get(c, "text"), row[i] if i < len(row) else "") for i, c in mapping.items()}
            if rec.get(ANCHOR[key]) is None:
                if out and any(rec.get(k) for k in TEXT_COLS):  # wrapped text row
                    for k in TEXT_COLS:
                        if rec.get(k) and out[-1].get(k):
                            out[-1][k] += " " + rec[k]
                continue
            out.append({c: rec.get(c) for c in cols} | {"_conf": 0.97})
    return out


# ----------------------------------------------------------------------------- per-document assembly


def _fv(value, raw, conf, source) -> FieldValue:
    return FieldValue(value=value, raw=raw, confidence=round(conf, 3), source=source, status="ok" if conf >= 0.8 else "review")


def _pick(cands: list[Cand], parse) -> tuple[object, Cand] | tuple[None, None]:
    for c in sorted(cands, key=lambda c: (c.priority, c.order)):
        v = parse(c.value)
        if v is not None:
            return v, c
    return None, None


def _currency(text: str) -> str | None:
    m = re.search(r"\b(MYR|USD|SGD|EUR)\b", text)
    return m.group(1) if m else ("MYR" if re.search(r"\bRM\b|ringgit", text, re.I) else None)


PARSERS = {"date": parse_date, "amount": parse_amount, "int": parse_int, "percent": parse_amount,
           "text": lambda s: re.sub(r"\s+", " ", s).strip() or None, "id": lambda s: s.split()[0].strip(" :,") if s.split() else None}


def _id_parser(fname: str):
    if fname.endswith("registration_no"):
        return lambda s: (m.group(0) if (m := re.search(r"\b\d{12}\b", s.replace(" ", ""))) else None)
    if fname == "account_number":
        return lambda s: (m.group(0).upper() if (m := re.search(r"[Xx\d]{4}-[Xx\d]{4}-\d{4}", s)) else None)
    return PARSERS["id"]


def extract(doc_type: str, parsed: ParsedDocument, use_engine_tables: bool = True, extra: dict | None = None,
            builtin: bool = True) -> tuple[dict[str, FieldValue], dict[str, list[dict]]]:
    """``extra``: labels mapped by an LLM for this document. ``builtin=False`` drops the built-in vocabulary (used only
    to evaluate the LLM mapping on its own)."""
    lines = parsed.lines
    specs = FIELD_SPECS.get(doc_type, {})
    vocab = build_vocab(doc_type, extra)
    if not builtin:
        vocab.fields = {k: [x for x in v if x in vocab.mapped] for k, v in vocab.fields.items()}
        vocab.fs_rows = {k: [x for x in v if x in vocab.mapped] for k, v in vocab.fs_rows.items()}
        vocab.columns = {k: {c: [x for x in v if x in vocab.mapped] for c, v in d.items()} for k, d in vocab.columns.items()}
    cands = kv_candidates(lines, doc_type, vocab)
    for cs in cands.values():  # values found through an LLM-mapped label always go to review
        for c in cs:
            if norm(c.label_text).startswith(tuple(vocab.mapped)) and vocab.mapped:
                c.conf *= 0.75
                c.source += " · label mapped by LLM"
    fields: dict[str, FieldValue] = {}
    for fname, (kind, _req, _label) in specs.items():
        if fname in cands:
            parse = _id_parser(fname) if kind == "id" else PARSERS[kind]
            v, c = _pick(cands[fname], parse)
            if c is not None:
                if kind == "amount":
                    v = abs(v)
                fields[fname] = _fv(v, c.value, 0.95 * c.conf, c.source)

    text = parsed.full_text
    first = [ln for ln in lines if ln.page == 1][:4]

    # period fields printed as one range
    for pfield, a, b in (("statement_period", "statement_period_start", "statement_period_end"), ("report_period", "period_start", "period_end")):
        if a in specs and pfield in cands:
            for c in sorted(cands[pfield], key=lambda c: (c.priority, c.order)):
                s, e = parse_period(c.value)
                if s and e:
                    fields[a], fields[b] = _fv(s, c.value, 0.95 * c.conf, c.source), _fv(e, c.value, 0.95 * c.conf, c.source)
                    break

    if "currency" in specs and "currency" in fields:
        fields["currency"].value = _currency(fields["currency"].raw or "") or fields["currency"].value
    elif "currency" in specs and (cur := _currency(text)):
        fields["currency"] = _fv(cur, None, 0.8, "currency code found in the document")

    if doc_type == "bank_statement" and first:
        bank = next((ln.text for ln in first if re.search(r"\bbank\b", ln.text, re.I)), None)
        if bank:
            fields["bank_name"] = _fv(bank.strip(), bank, 0.85 * min(ln.conf for ln in first), "issuer line at the top of the page")

    if doc_type == "invoice":
        for ln in lines[:8]:
            m = re.match(r"(.+?)\s*\(([^)]*?)(\d{12})\)", ln.text)
            if m:
                fields.setdefault("supplier_name", _fv(m.group(1).strip(), ln.text, 0.9 * ln.conf, "supplier line with registration number"))
                fields.setdefault("supplier_registration_no", _fv(m.group(3), ln.text, 0.9 * ln.conf, "supplier line with registration number"))
                break
        if "supplier_name" not in fields and first:
            fields["supplier_name"] = _fv(first[0].text.strip(), first[0].text, 0.7 * first[0].conf, "first line of the document")
        if "tax" in cands:
            v, c = _pick(cands["tax"], parse_amount)
            if c is not None:
                fields["tax_amount"] = _fv(abs(v), c.value, 0.95 * c.conf, c.source)
                rate = re.search(r"(\d+(?:\.\d+)?)\s*%", c.label_text)
                if rate:
                    fields["tax_rate"] = _fv(float(rate.group(1)), c.label_text, 0.95 * c.conf, "percentage in the tax label")

    if doc_type == "financial_statement":
        fields.update(_fs_rows(lines, vocab))
        if "company_name" not in fields and first:
            fields["company_name"] = _fv(first[0].text.strip(), first[0].text, 0.7, "first line of the document")
        if "registration_no" not in fields:
            m = re.search(r"\b\d{12}\b", text)
            if m:
                fields["registration_no"] = _fv(m.group(0), m.group(0), 0.75, "12-digit number in the document")

    tables: dict[str, list[dict]] = {}
    for tname in TABLE_SPECS.get(doc_type, {}):
        key = f"{tname}@{doc_type}" if f"{tname}@{doc_type}" in COLUMN_LABELS else tname
        rows = engine_table(parsed.tables, key, vocab.all_labels + ["total"], vocab.columns[key]) if use_engine_tables else []
        source = "engine table" if rows else "positional"
        if not rows:
            rows = positional_table(lines, key, doc_type, vocab)
        if doc_type == "bank_statement":
            rows = _fix_debit_credit(rows, fields.get("opening_balance"))
        for r in rows:
            r["_source"] = source
        tables[tname] = rows

    for fname in specs:
        if fname not in fields:
            fields[fname] = FieldValue(status="missing", note="not found in the document")
    return {k: fields[k] for k in specs}, tables


def _fs_rows(lines: list[Line], vocab: Vocab) -> dict[str, FieldValue]:
    """Financial statement rows: pick the current-year column using the header with the most recent year."""
    out = {}
    cur_x = None
    for ln in lines:
        years = [(int(m.group(0)), s) for s in ln.segments for m in [re.search(r"\b(19|20)\d{2}\b", s.text)] if m]
        if len(years) >= 2:
            cur_x = max(years, key=lambda y: y[0])[1].xc
            break
    for ln in lines:
        if not ln.segments:
            continue
        for fname, syns in vocab.fs_rows.items():
            if fname in out or not syns or not label_match(ln.segments[0].text, syns):
                continue
            nums = [(s, parse_amount(s.text)) for s in ln.segments[1:]]
            nums = [(s, v) for s, v in nums if v is not None]
            if not nums:
                continue
            s, v = min(nums, key=lambda n: abs(n[0].xc - cur_x)) if cur_x is not None else nums[0]
            src = "row '" + ln.segments[0].text.strip() + "', " + ("current-year column" if cur_x is not None else "first amount")
            conf = 0.95 * min(ln.segments[0].conf, s.conf) * (1 if cur_x is not None else 0.8)
            if norm(ln.segments[0].text).startswith(tuple(vocab.mapped)) and vocab.mapped:
                conf, src = conf * 0.75, src + " · label mapped by LLM"
            out[fname] = _fv(abs(v), s.text, conf, src)
            break
    return out


def _fix_debit_credit(rows: list[dict], opening: FieldValue | None) -> list[dict]:
    """If a row's amount sits in the wrong column (common on skewed scans), the running balance shows which it is."""
    prev = opening.value if opening and isinstance(opening.value, (int, float)) else None
    for r in rows:
        bal, d, c = r.get("balance"), r.get("debit"), r.get("credit")
        if prev is not None and bal is not None and (d is None) != (c is None):
            amt = d if d is not None else c
            as_is = prev + (c or 0) - (d or 0)
            swapped = prev + (d or 0) - (c or 0)
            if abs(as_is - bal) > 0.011 and abs(swapped - bal) <= 0.011:
                r["debit"], r["credit"] = (None, amt) if d is not None else (amt, None)
        prev = bal if bal is not None else prev
    return rows


def today() -> date:
    return date.today()
