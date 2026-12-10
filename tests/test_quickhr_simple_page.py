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
    monkeypatch.setattr(local_store, "SHIFT_NAMES", tmp_path / "shift_names.json")
    monkeypatch.setattr(local_store, "LOCAL_DIR", tmp_path)


def page(with_staff: bool) -> AppTest:
    data = build_roster(sample_cells())
    app = AppTest.from_file(PAGE, default_timeout=60)
    app.session_state["rrs.wb_bytes"] = data
    app.session_state["rrs.wb_sha"] = workbook_digest(data)
    if with_staff:
        app.session_state["rrs.directory"] = Directory([Employee(i, n) for i, n in SAMPLE_DIRECTORY])
    return app.run()


def test_without_staff_list_it_still_offers_a_test_run_and_a_roster_check() -> None:
    app = page(with_staff=False)
    assert not app.exception, [e.value for e in app.exception]
    assert any("without a QuickHR ID yet" in i.value for i in app.info)
    assert {m.label: m.value for m in app.metric}["Shifts to add"] == "0"
    (test,) = [b for b in app.button if b.label.startswith("Test run")]
    assert test.disabled  # no QuickHR login in tests
    assert "rrs.job" not in app.session_state or app.session_state["rrs.job"] is None


def test_preview_ids_are_never_run() -> None:
    from QuickHR.roster_importer.identity import PreviewResolver
    from QuickHR.roster_importer.parser import parse_workbook
    from QuickHR.roster_importer.planner import build_plan
    from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES
    from QuickHR.roster_importer.runner import MODE_VALIDATE, RunRejected, RunRequest, check_request

    parsed = parse_workbook(build_roster(sample_cells()), "Roster Dec 2026", 2026)
    preview = build_plan(parsed, PreviewResolver(None, []), DEFAULT_DATE_RULES, {}, "sel_244537")
    assert preview.ready and all(a.staff_id.startswith("?") for a in preview.ready)
    request = RunRequest(mode=MODE_VALIDATE, items=preview.ready[:1], company_id="sel_244537", email="e", password="p",
                         allow_live=False, approval=None, approval_digest_now="")
    with pytest.raises(RunRejected, match="real QuickHR staff ID"):
        check_request(request)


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


def test_adding_for_real_needs_three_ticks_in_order(monkeypatch) -> None:
    from QuickHR.roster_importer import browser

    monkeypatch.setattr(browser, "has_display", lambda: True)
    monkeypatch.setenv("QUICKHR_EMAIL", "ops@example.test")
    monkeypatch.setenv("QUICKHR_PASSWORD", "not-a-real-password")
    monkeypatch.setenv("QUICKHR_ALLOW_LIVE", "true")
    app = page(with_staff=True)
    assert not app.exception, [e.value for e in app.exception]
    assert not any(h.value.startswith("② Staff IDs") for h in app.markdown)  # the old staff step is gone
    ticks = [c for c in app.checkbox if c.key and c.key.startswith("rrs.confirm")]
    assert len(ticks) == 3 and [c.disabled for c in ticks] == [False, True, True]
    go = lambda: next(b for b in app.button if b.label.startswith("▶"))  # noqa: E731
    for i in range(3):
        assert go().disabled
        app.checkbox(key=f"rrs.confirm{i}").check().run()
    if not go().disabled:  # only blocked here when the test machine itself has no Chrome
        assert all(c.value for c in app.checkbox if c.key and c.key.startswith("rrs.confirm"))
    app.checkbox(key="rrs.confirm0").uncheck().run()
    assert go().disabled
    assert app.session_state["rrs.journal"].entries == {}


def test_renamed_shift_names_are_used_and_remembered() -> None:
    names = {"NFS": "GBTB-NORMAL-FT (new name)"}
    local_store.save_shift_names(names)
    assert local_store.load_shift_names() == names
    app = page(with_staff=True)
    assert not app.exception, [e.value for e in app.exception]
    assert app.session_state["rrs.shift_names"] == names
    shown = " ".join(" ".join(map(str, d.value["Shift"])) for d in app.dataframe if "Shift" in d.value)
    assert "GBTB-NORMAL-FT (new name)" in shown and "GBTB-NORMAL-AM" in shown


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


def test_test_run_without_ids_reads_staff_list_then_checks_shifts(monkeypatch) -> None:
    import time

    from QuickHR.roster_importer import browser
    from tests.test_quickhr_runner import FakeSite

    class LookupSite(FakeSite):
        headless = False

        def discover_employees(self):
            return Directory([Employee(i, n) for i, n in SAMPLE_DIRECTORY], source="fake schedule rows")

        def known_name(self, staff_id):
            return dict(SAMPLE_DIRECTORY).get(staff_id, "")

    sites: list[LookupSite] = []

    def factory(**_kw):
        sites.append(LookupSite())
        return sites[-1]

    monkeypatch.setattr(browser, "has_display", lambda: True)
    monkeypatch.setattr(browser, "SeleniumQuickHRSite", factory)
    monkeypatch.setenv("QUICKHR_EMAIL", "ops@example.test")
    monkeypatch.setenv("QUICKHR_PASSWORD", "not-a-real-password")
    app = page(with_staff=False)
    assert not app.exception, [e.value for e in app.exception]
    (test,) = [b for b in app.button if b.label.startswith("Test run")]
    assert not test.disabled
    test.click().run()
    job = app.session_state["rrs.job"]
    job["thread"].join(30)
    assert not job["thread"].is_alive()
    time.sleep(0.1)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    snap = job["progress"].snapshot()
    assert snap["state"] == "DONE", snap["message"]
    assert len(snap["results"]) == 27 and {s for s, _ in snap["results"].values()} == {"READY"}
    assert all(site.clicks == 0 for site in sites)  # nothing assigned
    assert len(app.session_state["rrs.directory"].employees) == len(SAMPLE_DIRECTORY)
    assert {m.label: m.value for m in app.metric}["Shifts to add"] == "27"
    assert any(d.label.startswith("Download the report") for d in app.get("download_button"))
    summary = [b.value for b in app.success]
    assert any(v.startswith("**Test run finished**") and "Nothing was saved to QuickHR" in v
               and "✅ Checked (not saved): **27**" in v for v in summary), summary
