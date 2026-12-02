"""Document classification by weighted keywords.

Transparent on purpose: the result lists the phrases that decided it. With five very different document types a
keyword model is accurate and explainable; an ML classifier would need far more varied training documents than a
synthetic set can honestly provide.
"""

from __future__ import annotations

import re

from bankdoc.schemas import Classification

KEYWORDS: dict[str, list[tuple[str, float]]] = {
    "bank_statement": [("statement of account", 4), ("account statement", 4), ("opening balance", 3), ("closing balance", 3),
                       ("brought forward", 3), ("carried forward", 3), ("withdrawal", 1.5), ("deposit", 1.5), ("balance", 1),
                       ("debit", 1), ("credit", 1), ("statement", 1)],
    "invoice": [("invoice", 4), ("bill to", 3), ("subtotal", 3), ("sub-total", 3), ("grand total", 2), ("due date", 2),
                ("payment due", 2), ("qty", 1.5), ("quantity", 1.5), ("unit price", 2), ("tax", 1)],
    "financial_statement": [("financial statements", 4), ("profit or loss", 3), ("financial position", 3), ("revenue", 2),
                            ("turnover", 2), ("gross profit", 2), ("total assets", 2), ("total equity", 2), ("profit for the year", 2),
                            ("financial year", 2), ("total liabilities", 1)],
    "company_registration": [("registration extract", 4), ("company particulars", 4), ("incorporat", 3), ("director", 2),
                             ("registered address", 2), ("registered office", 2), ("share capital", 2), ("paid-up capital", 2),
                             ("nature of business", 2), ("principal activity", 2), ("registry", 1.5)],
    "transaction_report": [("transaction report", 4), ("transaction listing", 4), ("number of transactions", 3),
                           ("transaction count", 3), ("reference", 1.5), ("ref no", 1.5), ("channel", 2), ("successful", 1.5),
                           ("failed", 1), ("pending", 1), ("status", 1.5), ("reporting period", 2), ("period covered", 2)],
}
MIN_SCORE = 4.0


def classify(text: str) -> Classification:
    t = re.sub(r"\s+", " ", text.lower())
    scores, evidence = {}, {}
    for dtype, kws in KEYWORDS.items():
        s, ev = 0.0, []
        for kw, w in kws:
            n = t.count(kw)
            if n:
                s += w * min(n, 3) ** 0.5  # repeated words count, with diminishing weight
                ev.append(kw)
        scores[dtype], evidence[dtype] = round(s, 2), ev
    best = max(scores, key=scores.get)
    total = sum(scores.values()) or 1.0
    if scores[best] < MIN_SCORE:
        return Classification(doc_type="unknown", confidence=0.0, scores=scores, evidence=[])
    return Classification(doc_type=best, confidence=round(scores[best] / total, 3), scores=scores, evidence=evidence[best][:8])
