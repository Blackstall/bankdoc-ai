"""Processing history and the review queue. ?doc=<id> opens one document on its own (a shareable review link)."""

import pandas as pd
import streamlit as st

from common import DOC_STATUS, TYPE_LABELS, footer, get, review_panel, setup

linked = st.query_params.get("doc")
if linked and linked.isdigit():
    setup("Review document")
    if st.button("Back to the list", icon=":material/arrow_back:"):
        del st.query_params["doc"]
        st.rerun()
    review_panel(int(linked))
    footer()
    st.stop()

setup("History and review", "Every processed document, its status and how many corrections it needed. Select a row to review it.")

stats = get("/api/stats")
c = st.columns(4)
c[0].metric("Documents processed", stats["documents"])
c[1].metric("Waiting for review", stats["by_status"].get("needs_review", 0))
c[2].metric("Approved", stats["by_status"].get("approved", 0))
c[3].metric("Corrections logged", stats["corrections"])
if stats["most_corrected_fields"]:
    st.caption("Most corrected fields: " + ", ".join(f"{k} ({v})" for k, v in stats["most_corrected_fields"].items()))

f1, f2 = st.columns(2)
status = f1.selectbox("Status", ["all", "needs_review", "clean", "approved"], format_func=lambda s: "All" if s == "all" else DOC_STATUS[s])
dtype = f2.selectbox("Type", ["all"] + list(TYPE_LABELS), format_func=lambda t: "All" if t == "all" else TYPE_LABELS[t])
docs = get("/api/documents", limit=500, **({"status": status} if status != "all" else {}), **({"doc_type": dtype} if dtype != "all" else {}))

if not docs:
    st.info("No documents yet. Process one on the first page.")
else:
    df = pd.DataFrame(docs)
    df["Type"] = df["doc_type"].map(TYPE_LABELS)
    df["Status"] = df["status"].map(DOC_STATUS)
    df["File"] = df["filename"].str.replace("\\", "/", regex=False).str.split("/").str[-1]
    view = df[["id", "File", "Type", "Status", "pages", "ocr_pages", "engine", "corrections", "uploaded_at"]].rename(
        columns={"id": "#", "pages": "Pages", "ocr_pages": "OCR pages", "engine": "Engine", "corrections": "Corrections", "uploaded_at": "Uploaded (UTC)"})
    sel = st.dataframe(view, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row")
    rows = sel.selection.rows if sel and sel.selection else []
    if rows:
        st.divider()
        review_panel(int(view.iloc[rows[0]]["#"]))
footer()
