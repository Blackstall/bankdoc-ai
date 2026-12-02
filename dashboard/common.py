"""Shared layout, API client and the document review panel."""

from __future__ import annotations

import os
import time

import altair as alt
import httpx
import pandas as pd
import streamlit as st

API = os.getenv("BANKDOC_API_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = httpx.Timeout(180, connect=5)

DISCLAIMER = (
    "An independent AI engineering proof of concept developed for professional portfolio and educational "
    "purposes using synthetic or publicly available data. This application is not affiliated with or endorsed "
    "by any financial institution."
)
TYPE_LABELS = {
    "bank_statement": "Bank statement", "invoice": "Invoice", "financial_statement": "Financial statement",
    "company_registration": "Company registration", "transaction_report": "Transaction report", "unknown": "Unknown",
}
STATUS_ICON = {"ok": "OK", "review": "Review", "missing": "Missing", "corrected": "Corrected"}
CHECK_ICON = {"pass": ":green[PASS]", "fail": ":red[FAIL]", "skipped": ":gray[SKIP]"}
DOC_STATUS = {"needs_review": "Needs review", "clean": "Clean", "approved": "Approved"}

CSS = """

<style>
  /* Institutional Graphite (see ai-engineering-portfolio/DESIGN.md) */
  @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=Inter:wght@400;500;600&family=Manrope:wght@500;600;700&display=swap');
  :root {--ig-ink:#111820; --ig-graphite:#252B33; --ig-oxford:#254A78; --ig-paper:#F5F4EF; --ig-silver:#D5D9DE; --ig-slate:#5B636D; --ig-mist:#EBECEE;}
  html, body, .stApp, .stMarkdown, [data-testid="stWidgetLabel"], button, input, textarea, select {font-family: 'Inter', 'Segoe UI', sans-serif;}
  .stApp {color: var(--ig-graphite);}
  .stApp :is(p, li, label, input, textarea, button, th, td, a, small, [data-testid="stMarkdownContainer"] span) {font-family: 'Inter', 'Segoe UI', sans-serif;}
  [data-testid="stDecoration"] {display: none;}
  .stApp :not(pre) > code {color: var(--ig-oxford); background: #E3EAF3; border-radius: 2px;}
  h1, h2, h3, h4 {font-family: 'Manrope', 'Inter', sans-serif !important; color: var(--ig-ink) !important; letter-spacing: -0.02em;}
  h1 {font-weight: 600 !important;}
  code, pre, kbd {font-family: 'IBM Plex Mono', Consolas, monospace !important;}
  .stApp {border-top: 3px solid var(--ig-ink);}
  [data-testid="stSidebar"] {background: var(--ig-paper); border-right: 1px solid var(--ig-silver);}
  [data-testid="stSidebarNav"] a {border-radius: 2px;}
  [data-testid="stSidebarNav"] a[aria-current="page"] {background: #E3EAF3; box-shadow: inset 2px 0 0 var(--ig-oxford);}
  [data-testid="stMetric"] {border: 1px solid var(--ig-silver); border-radius: 3px; padding: 12px 16px; background: #fff;}
  [data-testid="stMetricLabel"] p {font-family: 'IBM Plex Mono', monospace; font-size: 0.72rem !important;
                                     text-transform: uppercase; letter-spacing: 0.05em; color: var(--ig-slate);}
  [data-testid="stMetricValue"] {font-family: 'IBM Plex Mono', monospace; font-weight: 500; color: var(--ig-ink); font-variant-numeric: tabular-nums;}
  .stButton button, .stDownloadButton button, .stFormSubmitButton button {border-radius: 3px; font-weight: 500; box-shadow: none;}
  .stButton button[kind="secondary"]:hover, .stDownloadButton button:hover {border-color: var(--ig-graphite); color: var(--ig-ink);}
  [data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"] {border-radius: 2px !important;}
  [data-baseweb="tab-list"] {gap: 20px; border-bottom: 1px solid var(--ig-silver);}
  [data-baseweb="tab"] {padding-left: 0; padding-right: 0; font-weight: 500;}
  [data-baseweb="tab-highlight"] {background-color: var(--ig-oxford); height: 2px;}
  [data-testid="stExpander"] details {border-radius: 3px; border-color: var(--ig-silver);}
  [data-testid="stDataFrame"], [data-testid="stTable"] {border: 1px solid var(--ig-silver); border-radius: 3px;}
  [data-testid="stAlert"] {border-radius: 3px;}
  hr {border-color: var(--ig-silver) !important;}
  .synthetic {background: var(--ig-paper) !important; color: var(--ig-slate) !important; border: 1px solid var(--ig-silver) !important;
              border-radius: 2px !important; font-family: 'IBM Plex Mono', monospace; font-weight: 500 !important; letter-spacing: 0.08em !important;}
  .muted {color: var(--ig-slate) !important;}
  .badge, .pill {border-radius: 2px !important; font-weight: 500 !important; letter-spacing: 0.02em;}

  .block-container {padding-top: 2.2rem; max-width: 1360px;}
  h1 {font-size: 1.65rem !important; letter-spacing: -0.01em;}
  [data-testid="stMetricValue"] {font-size: 1.4rem;}
  .synthetic {background:#F5F4EF; color:#5B636D; border:1px solid #D5D9DE; padding:2px 8px; border-radius:4px;
              font-size:0.75rem; font-weight:600; letter-spacing:0.02em;}
  .muted {color:#5B636D; font-size:0.9rem;}
  .pill {display:inline-block; padding:2px 10px; border-radius:2px; font-weight:600; font-size:0.85rem;
         background:#254A78; color:#fff; margin-right:6px;}
</style>
"""


def _ig_altair_theme() -> dict:
    """Institutional Graphite chart defaults: Inter labels, hairline grid, no chart border."""
    return {"config": {
        "font": "Inter, Segoe UI, sans-serif",
        "view": {"stroke": None},
        "axisBand": {"grid": False},
        "axis": {"labelColor": "#5B636D", "titleColor": "#252B33", "gridColor": "#E6E8EB", "domainColor": "#D5D9DE",
                 "tickColor": "#D5D9DE", "labelFontSize": 11, "labelFont": "Inter, Segoe UI, sans-serif",
                 "titleFont": "Inter, Segoe UI, sans-serif", "titleFontSize": 11.5, "titleFontWeight": 500},
        "title": {"font": "Manrope, Inter, sans-serif", "color": "#111820"},
        "header": {"labelFont": "Inter, sans-serif", "titleFont": "Inter, sans-serif"},
        "legend": {"labelFont": "Inter, sans-serif", "titleFont": "Inter, sans-serif", "labelColor": "#252B33", "titleColor": "#5B636D", "labelFontSize": 11.5},
        "range": {"category": ["#254A78", "#7C93B2", "#252B33", "#B07A2A", "#4F6F5F", "#A9B1BA"]},
        "bar": {"color": "#254A78"}, "line": {"color": "#254A78"}, "area": {"color": "#254A78"},
    }}


try:  # Altair >= 5.5
    alt.theme.register("institutional_graphite", enable=True)(_ig_altair_theme)
except AttributeError:  # older Altair
    alt.themes.register("institutional_graphite", _ig_altair_theme)
    alt.themes.enable("institutional_graphite")


class ApiError(RuntimeError):
    pass


def _check(r: httpx.Response) -> httpx.Response:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text
        raise ApiError(f"{detail}")
    return r


def get(path: str, **params):
    return _check(httpx.get(f"{API}{path}", params=params, timeout=TIMEOUT)).json()


def get_bytes(path: str, **params) -> bytes:
    return _check(httpx.get(f"{API}{path}", params=params, timeout=TIMEOUT)).content


def post(path: str, json: dict | None = None, **kw):
    return _check(httpx.post(f"{API}{path}", json=json, timeout=TIMEOUT, **kw)).json()


def wait_for_api(timeout: float = 90) -> dict:
    deadline = time.monotonic() + timeout
    with st.spinner("Connecting to the extraction API..."):
        while True:
            try:
                return httpx.get(f"{API}/api/health", timeout=5).json()
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    st.error(f"The extraction API at {API} is not reachable.")
                    st.stop()
                time.sleep(1.5)


def setup(title: str, subtitle: str | None = None) -> dict:
    st.markdown(CSS, unsafe_allow_html=True)
    health = wait_for_api()
    with st.sidebar:
        st.markdown("**BankDoc AI**  \nDocument extraction and review")
        st.markdown('<span class="synthetic">SYNTHETIC DOCUMENTS ONLY</span>', unsafe_allow_html=True)
        st.caption(f"Engine `{health['engine']}` · docling {'installed' if health['docling_installed'] else 'not installed'}  \n"
                   f"LLM label mapping: `{health['llm']}`")
    st.title(title)
    if subtitle:
        st.markdown(f'<p class="muted">{subtitle}</p>', unsafe_allow_html=True)
    return health


def footer() -> None:
    st.divider()
    st.caption(DISCLAIMER)


# ----------------------------------------------------------------------------- review panel


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def review_panel(doc_id: int) -> None:
    """Preview, extracted fields and tables (editable), validation, audit trail and exports for one document."""
    try:
        doc = get(f"/api/documents/{doc_id}")
    except ApiError as e:
        st.error(str(e))
        return
    res = doc["result"]
    schema = get("/api/schema")
    dtype = res["classification"]["doc_type"]
    checks = res["validation"]
    failed = [c for c in checks if c["status"] == "fail"]

    st.markdown(f'<span class="pill">{TYPE_LABELS.get(dtype, dtype)}</span> '
                f'<span class="muted">{doc["filename"]} · document #{doc_id} · {DOC_STATUS.get(doc["status"], doc["status"])}</span>',
                unsafe_allow_html=True)
    c = st.columns(5)
    c[0].metric("Pages", res["pages"])
    c[1].metric("Read with OCR", res["ocr_pages"])
    c[2].metric("Checks failed", f"{len(failed)} / {sum(x['status'] != 'skipped' for x in checks)}")
    c[3].metric("Fields to review", sum(f["status"] in ("review", "missing") for f in res["fields"].values()))
    c[4].metric("Processing time", f"{res['timings_ms'].get('total', 0) / 1000:.2f} s")
    for ch in failed:
        st.error(f"**{ch['id']}**: {ch['message']}", icon=":material/rule:")
    for w in res["warnings"]:
        st.warning(w, icon=":material/warning:")
    if res.get("assist", {}).get("gained"):
        st.info(f"LLM label mapping ({res['assist'].get('model')}) found labels for: {', '.join(res['assist']['gained'])}. "
                "The model only chose which printed label belongs to which field; the values were read from the page.",
                icon=":material/smart_toy:")

    left, right = st.columns([5, 7], gap="large")
    with left:
        page = st.number_input("Page", 1, max(1, res["pages"]), 1, key=f"page_{doc_id}") - 1 if res["pages"] > 1 else 0
        st.image(get_bytes(f"/api/documents/{doc_id}/pages/{page}", width=900), use_container_width=True)

    with right:
        t_fields, t_tables, t_checks, t_audit, t_raw = st.tabs(["Fields", "Tables", "Validation", "Audit trail", "Raw engine output"])
        with t_fields:
            _fields_editor(doc_id, dtype, res, schema, doc["updated_at"])
        with t_tables:
            _tables_editor(doc_id, dtype, res, schema, doc["updated_at"])
        with t_checks:
            for ch in checks:
                st.markdown(f"{CHECK_ICON[ch['status']]} **{ch['id']}** — {ch['message']}")
        with t_audit:
            corr = doc["corrections"]
            if corr:
                st.dataframe(pd.DataFrame(corr)[["at", "reviewer", "target", "old_value", "new_value", "note"]].astype(str),
                             hide_index=True, use_container_width=True)
            else:
                st.caption("No corrections yet. Every change is logged here; the log is append-only.")
        with t_raw:
            st.caption(f"Engine `{res['engine']}` · classification scores {res['classification']['scores']}")
            for i, t in enumerate(res["raw_tables"][:8]):
                st.markdown(f"Table {i + 1} · page {t['page'] + 1 if isinstance(t['page'], int) else t['page']} · {t['source']}")
                st.dataframe(pd.DataFrame(t["rows"], columns=t["columns"] if t["columns"] and len(t["columns"]) == len(t["rows"][0] if t["rows"] else []) else None),
                             hide_index=True, use_container_width=True)
            st.json(res["timings_ms"], expanded=False)

    st.markdown("##### Actions")
    a1, a2, a3 = st.columns([3, 2, 4])
    with a1:
        types = [t for t in schema]
        new_type = st.selectbox("Document type", types, index=types.index(dtype) if dtype in types else 0,
                                format_func=lambda t: TYPE_LABELS[t], key=f"type_{doc_id}")
        if st.button("Re-extract as this type", key=f"reproc_{doc_id}", disabled=new_type == dtype):
            with st.spinner("Extracting..."):
                post(f"/api/documents/{doc_id}/reprocess", {"doc_type": new_type})
            st.rerun()
    with a2:
        st.write("")
        st.write("")
        if st.button("Approve document", type="primary", key=f"approve_{doc_id}", disabled=doc["status"] == "approved",
                     help="Marks the document as reviewed. Failed checks stay visible."):
            post(f"/api/documents/{doc_id}/approve", {"reviewer": st.session_state.get("reviewer", "reviewer")})
            st.rerun()
    with a3:
        st.write("Export")
        e1, e2, e3 = st.columns(3)
        stem = doc["filename"].replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        e1.download_button("JSON", get_bytes(f"/api/documents/{doc_id}/export", format="json"), f"{stem}.json", "application/json",
                           key=f"json_{doc_id}", use_container_width=True)
        e2.download_button("CSV (zip)", get_bytes(f"/api/documents/{doc_id}/export", format="csv"), f"{stem}_csv.zip", "application/zip",
                           key=f"csv_{doc_id}", use_container_width=True)
        e3.download_button("Excel", get_bytes(f"/api/documents/{doc_id}/export", format="xlsx"), f"{stem}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"xlsx_{doc_id}", use_container_width=True)


def _fields_editor(doc_id: int, dtype: str, res: dict, schema: dict, version: str = "") -> None:
    if dtype not in schema:
        st.info("Choose the document type below and re-extract to see fields.")
        return
    specs = schema[dtype]["fields"]
    rows = [{"field": k, "Field": s["label"] + (" *" if s["required"] else ""), "Value": _fmt(res["fields"].get(k, {}).get("value")),
             "Status": STATUS_ICON.get(res["fields"].get(k, {}).get("status", "missing")),
             "Confidence": res["fields"].get(k, {}).get("confidence", 0.0), "Source": res["fields"].get(k, {}).get("source", ""),
             "Kind": s["kind"]} for k, s in specs.items()]
    df = pd.DataFrame(rows)
    st.caption("Edit a value and save: it is parsed by kind (date, amount, ID...), all checks run again, and the change is logged. * required")
    edited = st.data_editor(
        df, key=f"fields_{doc_id}_{version}", hide_index=True, use_container_width=True, disabled=["Field", "Status", "Confidence", "Source", "Kind"],
        column_order=["Field", "Value", "Status", "Confidence", "Kind", "Source"],
        column_config={"Confidence": st.column_config.ProgressColumn(min_value=0, max_value=1, format="%.2f", width="small"),
                       "Value": st.column_config.TextColumn(width="medium"), "Source": st.column_config.TextColumn(width="medium")})
    changes = {r["field"]: r["Value"] for (_, r), (_, o) in zip(edited.iterrows(), df.iterrows(), strict=True) if (r["Value"] or "") != (o["Value"] or "")}
    note = st.text_input("Correction note (optional)", key=f"note_{doc_id}")
    if st.button(f"Save {len(changes)} correction(s)", disabled=not changes, key=f"save_fields_{doc_id}", type="primary"):
        try:
            post(f"/api/documents/{doc_id}/corrections", {"fields": changes, "note": note,
                                                           "reviewer": st.session_state.get("reviewer", "reviewer")})
            st.toast("Saved and re-validated", icon=":material/check:")
            st.rerun()
        except ApiError as e:
            st.error(str(e))


def _tables_editor(doc_id: int, dtype: str, res: dict, schema: dict, version: str = "") -> None:
    tables = schema.get(dtype, {}).get("tables", {})
    if not tables:
        st.caption("This document type has no line-item table; its rows are extracted as fields.")
        return
    for tname, cols in tables.items():
        rows = res["tables"].get(tname, [])
        st.markdown(f"**{tname.replace('_', ' ').title()}** · {len(rows)} rows")
        df = pd.DataFrame([{c: _fmt(r.get(c)) for c in cols} for r in rows], columns=cols)
        edited = st.data_editor(df, key=f"tbl_{doc_id}_{tname}_{version}", hide_index=False, use_container_width=True, num_rows="fixed")
        cells = [{"table": tname, "row": int(i), "column": c, "value": edited.at[i, c]}
                 for i in df.index for c in cols if (edited.at[i, c] or "") != (df.at[i, c] or "")]
        if st.button(f"Save {len(cells)} cell correction(s)", disabled=not cells, key=f"save_tbl_{doc_id}_{tname}"):
            try:
                post(f"/api/documents/{doc_id}/corrections", {"cells": cells, "reviewer": st.session_state.get("reviewer", "reviewer")})
                st.toast("Saved and re-validated", icon=":material/check:")
                st.rerun()
            except ApiError as e:
                st.error(str(e))
