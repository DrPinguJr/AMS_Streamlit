"""Every page registered in workspace_pages.py must load on a fresh session without crashing."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from workspace_pages import all_pages


REPO_ROOT = Path(__file__).resolve().parents[1]

# Home.py uses st.page_link, which only resolves when run through app.py's navigation.
# WhatsApp Monitor launches a real Chrome session as soon as it renders.
SKIPPED_PAGES = {"Home.py", "Lance/whatsapp/WhatsApp.py"}


def registered_pages() -> list[str]:
    return [page.path for page in all_pages()]


def test_app_registers_pages() -> None:
    pages = registered_pages()
    assert pages
    for page in pages:
        assert (REPO_ROOT / page).is_file(), page


@pytest.mark.parametrize("page", [page for page in registered_pages() if page not in SKIPPED_PAGES])
def test_page_loads_without_exception(page: str, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "whatsapp_requests.db"))
    app = AppTest.from_file(str(REPO_ROOT / page), default_timeout=60).run()
    assert not app.exception, [exception.value for exception in app.exception]
