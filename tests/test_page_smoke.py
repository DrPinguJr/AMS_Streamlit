"""Every page registered in workspace_pages.py must load on a fresh session without crashing."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from Contracts.document_profiles import PROFILES
from workspace_pages import HOME_PAGE, SECTIONS, all_pages


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_app_registers_pages() -> None:
    pages = [page.path for page in all_pages()]
    assert len(pages) == len(set(pages))
    for page in pages:
        assert (REPO_ROOT / page).is_file(), page


def test_home_renders_every_section_through_app_navigation(monkeypatch) -> None:
    # Home.py uses st.page_link, which only resolves when run through app.py's navigation.
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    app = AppTest.from_file(str(REPO_ROOT / "app.py"), default_timeout=30).run()
    assert not app.exception, [exception.value for exception in app.exception]
    subheaders = " ".join(header.value for header in app.subheader)
    for section in SECTIONS:
        assert section.name in subheaders
    # One card per contract type plus "Upload your own", then one per other page.
    other_pages = [page for page in all_pages() if page not in (HOME_PAGE, *SECTIONS[0].pages)]
    assert len(app.get("page_link")) == len(PROFILES) + 1 + len(other_pages)


@pytest.mark.parametrize("page", [page.path for page in all_pages() if page != HOME_PAGE])
def test_page_loads_without_exception(page: str) -> None:
    app = AppTest.from_file(str(REPO_ROOT / page), default_timeout=60).run()
    assert not app.exception, [exception.value for exception in app.exception]
