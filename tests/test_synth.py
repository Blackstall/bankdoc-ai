"""The synthetic generator is deterministic and its ground truth matches what it prints."""

import json
import random

from bankdoc import config
from bankdoc.synth import DEV_PLAN, INJECTIONS, Builder, build_set, render_pdf


def test_dev_truth_regenerates_identically(tmp_path):
    fresh = build_set(config.DEV_SEED, DEV_PLAN, "D", tmp_path)
    committed = json.loads((config.DEV_DIR / "truth.json").read_text(encoding="utf-8"))
    assert fresh == committed


def test_every_document_type_renders_with_disclaimer_mark():
    b = Builder(random.Random(1))
    import io

    import pdfplumber

    for dtype in INJECTIONS:
        doc = getattr(b, dtype)("X001", "A", None)
        with pdfplumber.open(io.BytesIO(render_pdf(doc))) as pdf:
            text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        assert config.SYNTHETIC_MARK in text


def test_injections_are_recorded():
    committed = json.loads((config.DEV_DIR / "truth.json").read_text(encoding="utf-8"))
    for t in committed:
        if t["injected"]:
            assert t["expected_failures"] == INJECTIONS[t["doc_type"]][t["injected"]]
        else:
            assert t["expected_failures"] == []
