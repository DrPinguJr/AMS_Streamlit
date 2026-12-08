import streamlit as st

import workspace_style
from access_control import require_access
from workspace_pages import HOME_PAGE, SECTIONS, WorkspacePage


st.set_page_config(page_title="AMS Workspace", page_icon=":material/work:", layout="wide")
require_access()
workspace_style.inject()


def as_streamlit_page(page: WorkspacePage) -> st.Page:
    return st.Page(page.path, title=page.title, icon=page.icon, url_path=page.url_path)


pg = st.navigation(
    {
        "": [as_streamlit_page(HOME_PAGE)],
        **{section.name: [as_streamlit_page(page) for page in section.pages] for section in SECTIONS},
    }
)

pg.run()
