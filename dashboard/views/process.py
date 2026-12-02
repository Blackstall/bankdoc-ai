"""Upload or pick a sample, extract, review."""

import os
from pathlib import Path

import streamlit as st

from common import TYPE_LABELS, ApiError, footer, post, review_panel, setup

SAMPLES = Path(__file__).resolve().parents[2] / "samples"

health = setup("Process a document", "Upload a PDF (digital or scanned) or try a synthetic sample. The document is classified, "
               "fields and tables are extracted and checked, and anything doubtful is marked for review.")

src, opts = st.columns([3, 2], gap="large")
with src:
    mode = st.radio("Source", ["Sample document", "Upload PDF"], horizontal=True, label_visibility="collapsed")
    if mode == "Upload PDF":
        up = st.file_uploader("PDF, up to 10 MB / 20 pages", type=["pdf"])
        data, name = (up.getvalue(), up.name) if up else (None, None)
    else:
        samples = sorted(SAMPLES.glob("*.pdf"))

        def label(p: Path) -> str:
            parts = p.stem.split("_")
            kind = "_".join(parts[1:-1]) if parts[-1] != "scan" else "_".join(parts[1:-2])
            return f"{TYPE_LABELS.get(kind, kind)} · layout {parts[-2] if parts[-1] == 'scan' else parts[-1]}" + (" · scanned" if parts[-1] == "scan" else "")

        pick = st.selectbox("Sample", samples, format_func=label)
        data, name = (pick.read_bytes(), pick.name) if pick else (None, None)
with opts:
    engines = ["default", "lite"] + (["docling"] if health["docling_installed"] else [])
    engine = st.selectbox("Engine", engines, format_func=lambda e: f"Server default ({health['engine']})" if e == "default" else e,
                          help="lite: text layer + RapidOCR for scanned pages. docling: adds the Docling layout model and "
                          "TableFormer (slower on CPU; the first run also loads the models).")
    forced = st.selectbox("Document type", ["detect"] + list(TYPE_LABELS)[:-1], format_func=lambda t: "Detect automatically" if t == "detect" else TYPE_LABELS[t])
    st.session_state["reviewer"] = st.text_input("Reviewer name (for the audit trail)", st.session_state.get("reviewer", "reviewer"))

if note := os.environ.get("BANKDOC_HOST_NOTE"):  # e.g. slow OCR on a free instance (set in render.yaml)
    st.caption(note)
if st.button("Extract", type="primary", disabled=data is None):
    with st.spinner("Reading, classifying, extracting and validating..."):
        try:
            out = post("/api/documents", files={"file": (name, data, "application/pdf")},
                       data={**({"engine": engine} if engine != "default" else {}), **({"doc_type": forced} if forced != "detect" else {})})
            st.session_state["doc_id"] = out["id"]
        except ApiError as e:
            st.error(f"Could not process the document: {e}")

if st.session_state.get("doc_id"):
    st.divider()
    review_panel(st.session_state["doc_id"])
footer()
