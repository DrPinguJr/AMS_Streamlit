"""Simple Roster Importer page: upload -> one button. Never writes from a plain rerun."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from QuickHR.roster_importer import local_store
from QuickHR.roster_importer.approval import workbook_digest
from QuickHR.roster_importer.identity import Directory, Employee
from QuickHR.roster_importer.synthetic import SAMPLE_DIRECTORY, build_roster, sample_cells

PAGE = str(Path(__file__).resolve().parents[1] / "QuickHR/pages/Roster_Importer.py")


@pytest.fixture(autouse=True)
def no_saved_files(monkeypatch, tmp_path):
    monkeypatch.setattr(local_store, "STAFF", tmp_path / "staff.csv")
    monkeypatch.setattr(local_store, "ALIASES", tmp_path / "aliases.csv")
    monkeypatch.setattr(local_store, "LOCAL_DIR", tmp_path)


def page(with_staff: bool) -> AppTest:
    data = build_roster(sample_cells())
    app = AppTest.from_file(PAGE, default_timeout=60)
    app.session_state["rrs.wb_bytes"] = data
    app.session_state["rrs.wb_sha"] = workbook_digest(data)
    if with_staff:
        app.session_state["rrs.directory"] = Directory([Employee(i, n) for i, n in SAMPLE_DIRECTORY])
    return app.run()


def test_without_staff_list_it_asks_for_it() -> None:
    app = page(with_staff=False)
    assert not app.exception, [e.value for e in app.exception]
    assert any("Load the staff list" in i.value for i in app.info)


def test_with_staff_list_shows_counts_and_never_writes_on_rerun() -> None:
    app = page(with_staff=True)
    assert not app.exception, [e.value for e in app.exception]
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Shifts to add"] == "27"
    (go,) = [b for b in app.button if b.label.startswith("▶")]
    assert go.disabled  # no confirmation, and no QuickHR login in tests
    app.run()
    assert app.session_state["rrs.journal"].entries == {}
    assert "rrs.job" not in app.session_state or app.session_state["rrs.job"] is None


def test_login_setup_writes_valid_toml_and_keeps_other_keys(monkeypatch, tmp_path) -> None:
    import tomllib

    from QuickHR.roster_importer import setup_secrets

    secrets = tmp_path / "secrets.toml"
    secrets.write_text('APP_PASSWORD = "keep-me"\nQUICKHR_ALLOW_LIVE = false\n')
    monkeypatch.setattr(setup_secrets, "SECRETS", secrets)
    answers = iter(["ops@example.test", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    monkeypatch.setattr(setup_secrets.getpass, "getpass", lambda _prompt: 'pa"ss\\word')
    assert setup_secrets.main() == 0
    data = tomllib.loads(secrets.read_text())
    assert data == {"APP_PASSWORD": "keep-me", "QUICKHR_EMAIL": "ops@example.test", "QUICKHR_PASSWORD": 'pa"ss\\word',
                    "QUICKHR_COMPANY_ID": "sel_244537", "QUICKHR_ALLOW_LIVE": True}
    assert oct(secrets.stat().st_mode & 0o777) == "0o600"


def test_website_mode_renders_and_explains_the_live_view(monkeypatch) -> None:
    from QuickHR.roster_importer import browser

    monkeypatch.setattr(browser, "has_display", lambda: False)
    monkeypatch.setattr(browser, "chromium_paths", lambda: ("/usr/bin/chromium", "/usr/bin/chromedriver"))
    app = page(with_staff=True)
    assert not app.exception, [e.value for e in app.exception]
    text = " ".join(e.value for e in [*app.info, *app.error, *app.warning])
    assert "login is not set up on the website" in text  # no secrets in tests
