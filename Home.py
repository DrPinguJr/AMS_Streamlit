from pathlib import Path

import streamlit as st

from workspace_pages import SECTIONS, WorkspacePage


TEMPLATE_DIR = Path(__file__).parent / "Contracts" / "templates"

st.markdown(
    """
    <style>
    .home-hero {
        padding: 2.2rem 2.4rem;
        border-radius: 1rem;
        background: linear-gradient(135deg, rgba(30, 144, 255, 0.14) 0%, rgba(255, 20, 147, 0.10) 100%);
        border: 1px solid rgba(128, 128, 128, 0.18);
        margin-bottom: 2rem;
    }
    .home-title {
        background: linear-gradient(135deg, #1e90ff 0%, #ff1493 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-size: 2.8rem !important;
        font-weight: 800;
        line-height: 1.15 !important;
        margin: 0;
    }
    .home-subtitle { font-size: 1.1rem !important; opacity: 0.75; margin: 0.4rem 0 1.1rem; }
    .home-chip {
        display: inline-block;
        padding: 0.2rem 0.75rem;
        margin: 0 0.4rem 0.4rem 0;
        border-radius: 999px;
        font-size: 0.85rem;
        background: rgba(30, 144, 255, 0.12);
        color: #1e90ff;
    }
    .home-section-note { opacity: 0.7; margin-top: -0.6rem; margin-bottom: 0.8rem; }
    .home-card-title { font-weight: 700; font-size: 1.1rem; margin: 0.1rem 0 0.25rem; }
    .home-card-text { opacity: 0.75; font-size: 0.95rem; min-height: 2.9rem; }
    .home-soon {
        display: inline-block;
        padding: 0.1rem 0.6rem;
        border-radius: 999px;
        font-size: 0.75rem;
        font-weight: 600;
        background: rgba(255, 20, 147, 0.12);
        color: #ff1493;
        margin-left: 0.4rem;
        vertical-align: middle;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

tool_count = sum(1 for section in SECTIONS for page in section.pages if not page.coming_soon)
template_count = len(list(TEMPLATE_DIR.rglob("*.docx")))

st.markdown(
    f"""
    <div class="home-hero">
        <div class="home-title">AMS Workspace</div>
        <div class="home-subtitle">Generate contracts and handle everyday HR work in one place.</div>
        <span class="home-chip">{tool_count} tools</span>
        <span class="home-chip">{template_count} Word templates</span>
        <span class="home-chip">DOCX &amp; PDF output</span>
    </div>
    """,
    unsafe_allow_html=True,
)


def render_card(page: WorkspacePage) -> None:
    with st.container(border=True, height="stretch"):
        badge = '<span class="home-soon">Coming soon</span>' if page.coming_soon else ""
        st.markdown(f"### :blue[{page.icon}]")
        st.markdown(f'<div class="home-card-title">{page.title}{badge}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="home-card-text">{page.description}</div>', unsafe_allow_html=True)
        st.page_link(
            page.path,
            label="Preview" if page.coming_soon else "Open",
            icon=":material/arrow_forward:",
        )


for section in SECTIONS:
    st.subheader(f"{section.icon} {section.name}")
    st.markdown(f'<div class="home-section-note">{section.description}</div>', unsafe_allow_html=True)
    columns = st.columns(2)
    for index, page in enumerate(section.pages):
        with columns[index % 2]:
            render_card(page)
    st.write("")
