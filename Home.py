import streamlit as st

from workspace_pages import SECTIONS


st.title("Lance Workspace")
st.caption("A local Streamlit workspace for Lance, Flexar, and contract tools.")

for section, pages in SECTIONS.items():
    st.subheader(section)
    for page in pages:
        st.page_link(page.path, label=page.title, icon=page.icon)

st.divider()

st.write("Add new project pages as separate folders, then register them in `workspace_pages.py`.")
