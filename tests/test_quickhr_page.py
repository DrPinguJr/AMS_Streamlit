"""Roster Importer page: renders a synthetic workbook, defaults to zero writes, never applies on rerun."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from QuickHR.roster_importer.approval import workbook_digest
from QuickHR.roster_importer.synthetic import build_roster, sample_cells

PAGE = str(Path(__file__).resolve().parents[1] / "QuickHR/pages/Roster_Importer_Advanced.py")


def loaded_page() -> AppTest:
    data = build_roster(sample_cells())
    app = AppTest.from_file(PAGE, default_timeout=60)
    app.session_state["rri.wb_bytes"] = data
    app.session_state["rri.wb_sha"] = workbook_digest(data)
    app.session_state["rri.wb_name"] = "synthetic_roster.xlsx"
    return app.run()


def button(app: AppTest, label: str):
    (match,) = [b for b in app.button if b.label == label]
    return match


def test_page_parses_and_defaults_to_zero_writes() -> None:
    app = loaded_page()
    assert not app.exception, [e.value for e in app.exception]
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Source slots"] == "34"
    assert metrics["Planned assignments"] == "0"  # no directory loaded: nothing resolves, nothing is planned
    assert any("Exact write set: 0" in md.value for md in app.markdown)
    assert button(app, "Apply selected").disabled
    assert button(app, "Freeze approval").disabled


def test_selection_freeze_and_live_flag_off_keeps_apply_disabled(monkeypatch) -> None:
    from QuickHR.roster_importer.identity import Directory, Employee
    from QuickHR.roster_importer.synthetic import SAMPLE_DIRECTORY

    app = loaded_page()
    app.session_state["rri.directory"] = Directory([Employee(i, n) for i, n in SAMPLE_DIRECTORY])
    app.run()
    assert {m.label: m.value for m in app.metric}["Planned assignments"] != "0"
    button(app, "Select all READY shown").click().run()
    write_set = next(md.value for md in app.markdown if "Exact write set" in md.value)
    assert "Exact write set: 0" not in write_set
    app.checkbox(key="rri.ack_sel").check().run()
    app.checkbox(key="rri.ack_prov").check().run()
    button(app, "Freeze approval").click().run()
    assert not app.exception, [e.value for e in app.exception]
    assert app.session_state["rri.approval"].count > 0
    # QUICKHR_ALLOW_LIVE is not set in tests, so live apply stays unavailable and nothing starts.
    assert button(app, "Apply selected").disabled
    assert app.session_state["rri.job"] is None
    app.run()  # a plain rerun never starts anything
    assert app.session_state["rri.job"] is None
