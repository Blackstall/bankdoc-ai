"""BankDoc AI dashboard entry point: page configuration and navigation."""

import streamlit as st

st.set_page_config(page_title="BankDoc AI", page_icon=":material/description:", layout="wide")

pages = [
    st.Page("views/process.py", title="Process document", icon=":material/upload_file:", default=True),
    st.Page("views/history.py", title="History and review", icon=":material/history:"),
    st.Page("views/evaluation.py", title="Extraction accuracy", icon=":material/insights:"),
    st.Page("views/about.py", title="How it works", icon=":material/info:"),
]
st.navigation(pages).run()
