"""Measured extraction accuracy (eval/run_eval.py against the generator's ground truth)."""

import altair as alt
import pandas as pd
import streamlit as st

from common import footer, get, setup

setup("Extraction accuracy", "Measured on synthetic documents with known ground truth. The dev set (layouts A and B) was used to build "
      "the rules; the test set adds layout C, whose labels, date format and table styles were never used during development.")

runs = get("/api/evaluation")

NAMES = {
    "dev_lite": ("Dev", "lite", "rules"), "dev_docling": ("Dev", "docling", "rules"),
    "dev_lite_llm": ("Dev", "lite", "rules + LLM"), "dev_lite_llmonly": ("Dev", "lite", "LLM labels only"),
    "history/test_lite_run1_rules_only": ("Test run 1", "lite", "rules"), "history/test_docling_run1_rules_only": ("Test run 1", "docling", "rules"),
    "test_lite_llm": ("Test run 2", "lite", "rules + LLM"), "test_docling_llm": ("Test run 2", "docling", "rules + LLM"),
    "test_lite_llmonly": ("Test run 2", "lite", "LLM labels only"),
}
rows = []
for key, (s, eng, mode) in NAMES.items():
    if key not in runs:
        continue
    a = runs[key]["aggregate"]
    rows.append({"Set": s, "Engine": eng, "Labels": mode, "Docs": a["documents"], "Type accuracy %": a["classification_accuracy_pct"],
                 "Field accuracy %": a["fields"]["accuracy_pct"], "Row recall %": a["tables"]["row_recall_pct"],
                 "Cell accuracy %": a["tables"]["cell_accuracy_pct"],
                 "Errors caught": f"{a['validation']['detected']}/{a['validation']['documents_with_injected_error']}",
                 "False alarms": f"{a['validation']['false_alarms']}/{a['validation']['clean_documents']}",
                 "Wrong fields flagged %": a["review"]["wrong_flagged_pct"], "p50 s/doc": a["seconds_per_document"]["p50"],
                 "Scanned p50 s": a["seconds_per_document"]["scanned_p50"]})
df = pd.DataFrame(rows)
st.dataframe(df, hide_index=True, use_container_width=True)
st.caption("Field accuracy: extracted value equals the printed value (dates as ISO dates, amounts within 0.01). Row recall: table rows "
           "reproduced exactly. Errors caught: documents with a deliberate inconsistency where the expected check failed. "
           "Wrong fields flagged: of the fields that were wrong, how many the app had already marked review or missing.")

st.subheader("Held-out test set by layout")
grp = []
for key in ("history/test_lite_run1_rules_only", "test_lite_llm", "test_docling_llm", "test_lite_llmonly"):
    if key not in runs:
        continue
    s, eng, mode = NAMES[key]
    for g, v in runs[key]["aggregate"]["by_group"].items():
        if g.startswith("layout:") or g in ("digital", "scanned"):
            label = g.replace("layout:", "Layout ").replace("digital", "Digital").replace("scanned", "Scanned")
            grp.append({"Run": f"{s} · {eng} · {mode}", "Group": label, "Field accuracy %": v["fields"]["accuracy_pct"],
                        "Row recall %": v["tables"]["row_recall_pct"]})
g = pd.DataFrame(grp)
if not g.empty:
    metric = st.radio("Metric", ["Field accuracy %", "Row recall %"], horizontal=True)
    order = list(dict.fromkeys(g["Run"]))  # run 1 rules, run 2 lite + LLM, run 2 docling + LLM, LLM labels only
    palette = {"rules": "#A9B1BA", "lite · rules + LLM": "#254A78", "docling · rules + LLM": "#7C93B2", "LLM labels only": "#B07A2A"}
    colors = [next(c for k, c in palette.items() if r.endswith(k)) for r in order]
    chart = alt.Chart(g).mark_bar().encode(
        x=alt.X("Run:N", title=None, sort=order, axis=alt.Axis(labels=False, ticks=False)),
        y=alt.Y(f"{metric}:Q", scale=alt.Scale(domain=[0, 100])),
        color=alt.Color("Run:N", sort=order, legend=alt.Legend(orient="bottom", columns=1, title=None, labelLimit=400),
                        scale=alt.Scale(domain=order, range=colors)),
        column=alt.Column("Group:N", title=None, sort=["Layout A", "Layout B", "Layout C", "Digital", "Scanned"]),
        tooltip=["Run", "Group", metric]).properties(width=120, height=260)
    st.altair_chart(chart, theme=None)
    st.markdown(
        "Layouts A and B are close to perfect because the rules were written for them. **Layout C is the honest number**: "
        "with rules alone it scored 25% of fields and no table rows. The LLM label-mapping step (a 3B local model choosing "
        "which printed label belongs to which field) lifts it to 44.5%, still well below A and B.\n\n"
        "How the test set was used: run 1 measured the rules. Its layout C result is why the LLM step was built, so run 2 "
        "is not a fully blind estimate. The LLM step itself was tuned only on the dev set, with the built-in labels switched "
        "off to imitate unseen wording, and the test set was then run once more. No layout C labels were added to the rules.")

with st.expander("Fields most often wrong (test run 2, lite, rules + LLM)"):
    if "test_lite_llm" in runs:
        pf = runs["test_lite_llm"]["aggregate"]["per_field_accuracy"]
        st.dataframe(pd.DataFrame([{"Field": k, "Correct": v} for k, v in pf.items()]), hide_index=True, use_container_width=True)
footer()
