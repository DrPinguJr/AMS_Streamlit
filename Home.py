from dataclasses import dataclass

import streamlit as st

from Contracts.document_profiles import PROFILES
from workspace_pages import SECTIONS, WorkspacePage


CONTRACTS_PAGE = "Contracts/pages/Contract_Generator.py"


st.markdown(
    f"""
    <div class="home-hero">
        <div class="ws-title">AMS Workspace</div>
        <div class="ws-subtitle">Generate contracts and handle everyday HR work in one place.</div>
        <span class="home-chip">{len(PROFILES)} contract types</span>
        <span class="home-chip">One person or a whole list</span>
        <span class="home-chip">PDF &amp; Word output</span>
    </div>
    """,
    unsafe_allow_html=True,
)


@dataclass(frozen=True)
class Card:
    title: str
    description: str
    icon: str
    path: str
    query_params: dict[str, str] | None = None
    coming_soon: bool = False


def cards_for(page: WorkspacePage) -> list[Card]:
    """The Contracts page gets one card per document type, each opening it pre-selected."""
    if page.path == CONTRACTS_PAGE:
        return [
            *(Card(p.title, p.description, p.icon, page.path, {"doc": p.key}) for p in PROFILES),
            Card(
                "Upload your own",
                "Fill any Word template with {{ placeholders }}.",
                ":material/upload_file:",
                page.path,
                {"doc": "upload"},
            ),
        ]
    return [Card(page.title, page.description, page.icon, page.path, coming_soon=page.coming_soon)]


def render_card(card: Card) -> None:
    with st.container(border=True, height="stretch"):
        badge = '<span class="home-soon">Coming soon</span>' if card.coming_soon else ""
        st.markdown(f"### :blue[{card.icon}]")
        st.markdown(f'<div class="home-card-title">{card.title}{badge}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="home-card-text">{card.description}</div>', unsafe_allow_html=True)
        st.page_link(
            card.path,
            label="Preview" if card.coming_soon else "Open",
            icon=":material/arrow_forward:",
            query_params=card.query_params,
        )


for section in SECTIONS:
    st.subheader(f"{section.icon} {section.name}")
    st.markdown(f'<div class="home-section-note">{section.description}</div>', unsafe_allow_html=True)
    columns = st.columns(3)
    cards = [card for page in section.pages for card in cards_for(page)]
    for index, card in enumerate(cards):
        with columns[index % 3]:
            render_card(card)
    st.write("")
