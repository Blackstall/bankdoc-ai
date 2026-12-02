"""End-to-end extraction on committed synthetic PDFs, compared with the generator's ground truth."""

import pytest

from bankdoc.engines import DocumentError, check_pdf, estimate_skew
from bankdoc.pipeline import clean_tables, process
from bankdoc.schemas import FIELD_SPECS
from conftest import dev_pdf


def _same(kind, a, b):
    if a is None or b is None:
        return a is b
    if kind in ("amount", "percent"):
        return abs(float(a) - float(b)) <= 0.011
    return str(a).strip().lower() == str(b).strip().lower()


@pytest.mark.parametrize("prefix", ["D001", "D009", "D012", "D017", "D019", "D025", "D027", "D033", "D035"])
def test_digital_documents_match_truth(prefix, dev_truth):
    data, name = dev_pdf(prefix)
    t = dev_truth[prefix]
    res = process(data, name, engine="lite", llm=False)
    assert res.classification.doc_type == t["doc_type"]
    assert res.ocr_pages == 0
    wrong = {f: (t["fields"].get(f), res.fields[f].value) for f, (kind, _r, _l) in FIELD_SPECS[t["doc_type"]].items()
             if not _same(kind, t["fields"].get(f), res.fields[f].value)}
    assert not wrong
    tables = clean_tables(res.tables)
    for tname, rows in t["tables"].items():
        assert len(tables[tname]) == len(rows)
    failed = {c.id for c in res.validation if c.status == "fail"}
    assert set(t["expected_failures"]) <= failed


def test_scanned_document_is_read_with_ocr(dev_truth):
    data, name = dev_pdf("D005")
    t = dev_truth["D005"]
    res = process(data, name, engine="lite", llm=False)
    assert res.ocr_pages >= 1
    assert res.classification.doc_type == "bank_statement"
    assert res.fields["account_number"].value == t["fields"]["account_number"]
    assert any("OCR" in w for w in res.warnings)


def test_injected_error_is_caught(dev_truth):
    injected = [t for t in dev_truth.values() if t["injected"] and not t["scanned"]]
    assert injected
    t = injected[0]
    data, name = dev_pdf(t["doc_id"])
    res = process(data, name, engine="lite", llm=False)
    failed = {c.id for c in res.validation if c.status == "fail"}
    assert set(t["expected_failures"]) <= failed
    assert res.needs_review


def test_reviewer_type_override():
    data, name = dev_pdf("D009")
    res = process(data, name, engine="lite", doc_type="bank_statement", llm=False)
    assert res.classification.doc_type == "bank_statement"
    assert res.classification.evidence == ["set by reviewer"]


def test_rejects_non_pdf_and_oversize(monkeypatch):
    with pytest.raises(DocumentError):
        check_pdf(b"hello")
    from bankdoc import config

    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0)
    with pytest.raises(DocumentError):
        check_pdf(b"%PDF-1.4 tiny")


def test_deskew_estimates_rotation():
    from PIL import Image, ImageDraw

    img = Image.new("L", (800, 600), 255)
    d = ImageDraw.Draw(img)
    for y in range(60, 560, 24):
        d.rectangle([60, y, 740, y + 8], fill=0)
    rotated = img.rotate(1.0, fillcolor=255, expand=False)
    assert abs(abs(estimate_skew(rotated)) - 1.0) <= 0.3
