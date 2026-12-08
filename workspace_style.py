"""Shared look for every workspace page. app.py injects it once per run."""

import streamlit as st

GRADIENT = "linear-gradient(135deg, #1e90ff 0%, #ff1493 100%)"

CSS = f"""
<style>
.ws-title {{
    background: {GRADIENT};
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    font-size: 2.8rem !important;
    font-weight: 800;
    line-height: 1.15 !important;
    margin: 0;
}}
.ws-subtitle {{ font-size: 1.1rem !important; opacity: 0.75; margin: 0.4rem 0 1.2rem; }}
.ws-section {{
    font-size: 1.15rem !important;
    font-weight: 600;
    color: #1e90ff;
    border-bottom: 1px solid rgba(128, 128, 128, 0.2);
    padding-bottom: 0.3rem;
    margin-bottom: 0.6rem;
}}
.home-hero {{
    padding: 2.2rem 2.4rem;
    border-radius: 1rem;
    background: linear-gradient(135deg, rgba(30, 144, 255, 0.14) 0%, rgba(255, 20, 147, 0.10) 100%);
    border: 1px solid rgba(128, 128, 128, 0.18);
    margin-bottom: 2rem;
}}
.home-chip {{
    display: inline-block;
    padding: 0.2rem 0.75rem;
    margin: 0 0.4rem 0.4rem 0;
    border-radius: 999px;
    font-size: 0.85rem;
    background: rgba(30, 144, 255, 0.12);
    color: #1e90ff;
}}
.home-section-note {{ opacity: 0.7; margin-top: -0.6rem; margin-bottom: 0.8rem; }}
.home-card-title {{ font-weight: 700; font-size: 1.1rem; margin: 0.1rem 0 0.25rem; }}
.home-card-text {{ opacity: 0.75; font-size: 0.95rem; min-height: 2.9rem; }}
.home-soon {{
    display: inline-block;
    padding: 0.1rem 0.6rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 600;
    background: rgba(255, 20, 147, 0.12);
    color: #ff1493;
    margin-left: 0.4rem;
    vertical-align: middle;
}}
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def page_header(title: str, subtitle: str) -> None:
    st.markdown(f'<div class="ws-title">{title}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ws-subtitle">{subtitle}</div>', unsafe_allow_html=True)


def section(title: str) -> None:
    st.markdown(f'<div class="ws-section">{title}</div>', unsafe_allow_html=True)
