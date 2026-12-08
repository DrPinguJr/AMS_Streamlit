import streamlit as st

from Flexar.BlueSG.cloud_access_control import require_cloud_access
from workspace_pages import HOME_PAGE, SECTIONS, WorkspacePage


st.set_page_config(page_title="Lance Workspace", layout="wide")
require_cloud_access()


def as_streamlit_page(page: WorkspacePage) -> st.Page:
    return st.Page(page.path, title=page.title, icon=page.icon, url_path=page.url_path)


pg = st.navigation(
    {
        "Home": [as_streamlit_page(HOME_PAGE)],
        **{section: [as_streamlit_page(page) for page in pages] for section, pages in SECTIONS.items()},
    }
)

pg.run()
