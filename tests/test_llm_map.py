"""LLM label mapping with a fake model: the model can only choose labels, and bad choices are dropped."""

from bankdoc import llm_map, pipeline
from bankdoc.engines import get_engine
from conftest import dev_pdf


def _parsed(prefix):
    data, _ = dev_pdf(prefix)
    return get_engine("lite").parse(data)


def test_snippets_exclude_values_and_names():
    snippets = [t for t, _c in llm_map.label_snippets(_parsed("D012"))]
    assert "Invoice Number" in snippets and "Customer" in snippets and "Grand Total" in snippets
    assert not any(s.endswith(("Bhd.", "Berhad")) for s in snippets)  # company names are values
    assert not any(llm_map.parse_amount(s) is not None for s in snippets)


def test_mapping_reads_values_from_page(monkeypatch):
    """Rules switched off; the fake model maps labels; values must come from the document."""
    answers = {"field:invoice_number": "Invoice Number", "field:customer_name": "Customer", "field:total_amount": "Grand Total",
               "field:subtotal": "Gemilang Trading Sdn. Bhd.",  # a value, not a label: not in the enum, must be ignored
               "field:due_date": "Grand Total",  # next to it is an amount, not a date: dropped by the kind check
               "field:supplier_name": "Customer"}  # same snippet as customer_name: ambiguous, both dropped
    monkeypatch.setattr(llm_map, "provider", lambda: ("fake", "fake-model"))
    monkeypatch.setattr(llm_map, "chat_json", lambda system, user, schema: answers)
    data, name = dev_pdf("D012")
    res = pipeline.process(data, name, engine="lite", llm=True, builtin=False)
    assert res.fields["invoice_number"].value == "2026-96314"
    assert res.fields["total_amount"].value == 8961.56
    assert "label mapped by LLM" in res.fields["invoice_number"].source
    assert res.fields["invoice_number"].confidence < 0.8  # LLM-mapped values always go to review
    assert res.fields["customer_name"].value is None  # its snippet was also chosen for supplier_name
    assert res.fields["due_date"].value is None
    assert res.fields["subtotal"].value is None
    assert set(res.assist["mapped"]) == {"invoice_number", "total_amount"}


def test_kind_check_rejects_label_without_matching_value():
    assert not llm_map._fits("date", "Gemilang Trading", set())
    assert llm_map._fits("date", "11 Jan 2026", set())
    assert not llm_map._fits("amount", "", set())
    assert not llm_map._fits("text", "Account Number", {"account number"})


def test_llm_failure_keeps_rule_result(monkeypatch):
    def boom(*_a, **_k):
        raise TimeoutError("model timed out")

    monkeypatch.setattr(llm_map, "provider", lambda: ("fake", "fake-model"))
    monkeypatch.setattr(llm_map, "chat_json", boom)
    data, name = dev_pdf("D012")
    res = pipeline.process(data, name, engine="lite", llm=True, builtin=False)
    assert res.assist["used"] is False and "timed out" in res.assist["error"]
    assert res.classification.doc_type == "invoice"


def test_no_llm_call_when_rules_found_everything(monkeypatch):
    calls = []
    monkeypatch.setattr(llm_map, "provider", lambda: ("fake", "fake-model"))
    monkeypatch.setattr(llm_map, "chat_json", lambda *a: calls.append(a) or {})
    data, name = dev_pdf("D001")
    res = pipeline.process(data, name, engine="lite", llm=True)
    assert not calls and not res.assist
