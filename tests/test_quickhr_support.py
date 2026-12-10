"""Config, identity, cells, approval and export helpers for the roster importer."""

from __future__ import annotations

import io
import unicodedata
from datetime import date

import openpyxl
import pandas as pd
import pytest

from QuickHR.roster_importer.approval import approval_valid, freeze, inputs_digest
from QuickHR.roster_importer.cells import Card, classify_cell, map_month, map_week, parse_hours, verify_after_add
from QuickHR.roster_importer.config import load_config
from QuickHR.roster_importer.export import escape_cell, to_csv, to_xlsx
from QuickHR.roster_importer.identity import (
    Alias, Directory, Employee, Resolver, aliases_to_csv, load_aliases_csv, load_directory_csv, parse_picker_label,
)
from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES, rules_from_json, rules_to_json
from QuickHR.roster_importer.templates import PROJECT, TEMPLATES, label_for, pick_option
from tests.quickhr_helpers import plan_for

SECRET = "hunter2-not-real"


# --- config ---------------------------------------------------------------------------------------

def test_missing_secrets_allow_offline_only() -> None:
    config = load_config({}, {})
    assert not config.has_credentials and config.allow_live is False and config.company_id == "sel_244537"


@pytest.mark.parametrize("value", ["false", "true", "True", 1, "yes"])
def test_live_flag_must_be_a_real_boolean(value) -> None:
    config = load_config({"QUICKHR_ALLOW_LIVE": value}, {})
    assert config.allow_live is False and config.problems


def test_live_flag_true_boolean_enables() -> None:
    assert load_config({"QUICKHR_ALLOW_LIVE": True}, {}).allow_live is True
    assert load_config({"QUICKHR_ALLOW_LIVE": False}, {}).allow_live is False


def test_environment_fallback_is_exact() -> None:
    assert load_config({}, {"QUICKHR_ALLOW_LIVE": "true"}).allow_live is True
    assert load_config({}, {"QUICKHR_ALLOW_LIVE": "TRUE"}).allow_live is False
    config = load_config({}, {"QUICKHR_EMAIL": "a@b.test", "QUICKHR_PASSWORD": SECRET})
    assert config.has_credentials


def test_redacted_check_never_shows_the_password() -> None:
    config = load_config({"QUICKHR_EMAIL": "ops@example.test", "QUICKHR_PASSWORD": SECRET}, {})
    text = repr(config) + str(config.redacted())
    assert SECRET not in text and "ops@example.test" not in text


def test_placeholders_and_sandbox_are_refused() -> None:
    assert not load_config({"QUICKHR_EMAIL": "replace locally", "QUICKHR_PASSWORD": "replace locally"}, {}).has_credentials
    sandbox = load_config({"QUICKHR_COMPANY_ID": "sel_249133"}, {})
    assert sandbox.company_id == "" and sandbox.problems


# --- identity -------------------------------------------------------------------------------------

def test_directory_csv_keeps_ids_as_text() -> None:
    directory = load_directory_csv(b"Staff ID,Full Name\n00123,Alice Example\nAMS_9,Bala Sample\n")
    assert [e.staff_id for e in directory.employees] == ["00123", "AMS_9"]


def test_directory_needs_id_and_name_columns() -> None:
    with pytest.raises(ValueError):
        load_directory_csv(b"Name\nAlice\n")


def test_nfc_whitespace_and_case_match_but_punctuation_is_kept() -> None:
    decomposed = unicodedata.normalize("NFD", "Zoé  Example")
    resolver = Resolver(Directory([Employee("1", "ZOÉ EXAMPLE"), Employee("2", "Alyaa' Test")]), [])
    assert resolver.resolve(decomposed).staff_id == "1"
    assert resolver.resolve("Alyaa’ Test").status == "UNRESOLVED"  # curly vs straight apostrophe needs an alias


def test_alias_must_point_at_a_directory_id() -> None:
    resolver = Resolver(Directory([Employee("1", "Alice Example")]), [Alias("Alice E", "999")])
    assert resolver.resolve("Alice E").status == "INVALID_ALIAS"


def test_conflicting_aliases_are_rejected() -> None:
    resolver = Resolver(Directory([Employee("1", "A"), Employee("2", "B")]), [Alias("X", "1"), Alias("x", "2")])
    assert resolver.resolve("X").status == "INVALID_ALIAS"


def test_alias_without_quickhr_name_matches_by_id_only() -> None:
    by_id = Resolver(None, [Alias("Alice", "1")]).resolve("Alice")
    assert (by_id.status, by_id.staff_id, by_id.name_checked) == ("ALIAS", "1", False)
    named = Resolver(None, [Alias("Alice", "1", "Alice Example")]).resolve("Alice")
    assert named.matched_name == "Alice Example" and named.name_checked


def test_employee_map_sheet_in_the_roster_is_read() -> None:
    from QuickHR.roster_importer.identity import read_workbook_map
    from QuickHR.roster_importer.synthetic import build_roster

    wb = openpyxl.load_workbook(io.BytesIO(build_roster({"F5": "Alice"})))
    sheet = wb.create_sheet("Employee Map")
    sheet.append(["name", "employee_id"])
    sheet.append(["Alice", "SYN_001"])
    sheet.append(["Bala", 1234.0])
    buffer = io.BytesIO()
    wb.save(buffer)
    assert read_workbook_map(buffer.getvalue()) == [Alias("Alice", "SYN_001"), Alias("Bala", "1234")]
    assert read_workbook_map(build_roster({})) == []


def test_alias_csv_round_trip() -> None:
    aliases = [Alias("Tan Wei Xuan, Ariel", "007", "Tan Wei Xuan Ariel")]
    assert load_aliases_csv(aliases_to_csv(aliases)) == aliases


def test_picker_label_parsing() -> None:
    assert parse_picker_label("Alice Example (SYN_001)") == Employee("SYN_001", "Alice Example")
    assert parse_picker_label("-- Select Employees --") is None


# --- templates / rules ------------------------------------------------------------------------------

def test_option_matching_is_exact_after_case_and_space_only() -> None:
    label = label_for("NSAS")
    assert label == "Pjt - Bokseng (gbtb) - GBTB-NORMAL-( 9am to 3.30pm )"
    options = ["PJT - BOKSENG (GBTB) -  GBTB-NORMAL-( 9am to 3.30pm )", "Pjt - Bokseng (gbtb) - GBTB-NORMAL-(9am to 3.30pm)"]
    assert pick_option(options, label) == 0
    with pytest.raises(LookupError):
        pick_option([label, label.upper()], label)  # duplicate
    with pytest.raises(LookupError):
        pick_option(["Pjt - Bokseng (gbtb) - GBTB-NORMAL-AM extra"], label_for("NAS"))  # no substring matches


def test_reviewed_label_override() -> None:
    assert label_for("NSAS", {"NSAS": "Pjt - Bokseng (gbtb) - GBTB-NORMAL-( 9am to 3.30pm )"}).endswith("3.30pm )")
    assert TEMPLATES["NSAS"].end == "15:30"


def test_rules_json_round_trip_and_validation() -> None:
    assert rules_from_json(rules_to_json(DEFAULT_DATE_RULES)) == DEFAULT_DATE_RULES
    with pytest.raises(ValueError):
        rules_from_json('{"19": {"kind": "LAUNCH"}}')  # must be a full ISO date
    with pytest.raises(ValueError):
        rules_from_json('{"2027-01-19": {"kind": "LAUNCH", "foh_pm_only": "yes"}}')


# --- cells ------------------------------------------------------------------------------------------

def test_hours_parsing() -> None:
    assert parse_hours("10:00 - 16:00") == ("10:00", "16:00")
    assert parse_hours("9:00 AM - 3:30 PM") == ("09:00", "15:30")
    assert parse_hours("-") is None


def test_december_to_january_week_mapping() -> None:
    headings = ["Mon 28", "Tue 29", "Wed 30", "Thu 31", "Fri 01", "Sat 02", "Sun 03"]
    mapping = map_week("28 Dec 2026", headings)
    assert mapping[date(2027, 1, 3)] == 6 and mapping[date(2026, 12, 28)] == 0


def test_month_view_mapping() -> None:
    headings = [f"{d:02d} {day}" for d, day in zip(range(1, 32), ["TUE", "WED", "THU", "FRI", "SAT", "SUN", "MON"] * 5)]
    mapping = map_month("Dec 2026", headings)
    assert mapping[date(2026, 12, 1)] == 0 and mapping[date(2026, 12, 31)] == 30 and len(mapping) == 31
    with pytest.raises(ValueError):
        map_month("Dec 2026", headings[:30])  # a day missing
    with pytest.raises(ValueError):
        map_month("Nov 2026", headings[:30])  # 1 Nov 2026 is a Sunday, not a Tuesday


def test_week_mapping_safe_stop_on_mismatch() -> None:
    with pytest.raises(ValueError):
        map_week("28 Dec 2026", ["Mon 28", "Tue 29", "Wed 30", "Thu 31", "Fri 02", "Sat 03", "Sun 04"])
    with pytest.raises(ValueError):
        map_week("28 Dec 2026", ["Mon 28"])


def test_verify_after_add_requires_exactly_one_new_card() -> None:
    _, plan = plan_for({"E43": "Evan Fixture", "E44": "Evan Fixture"})
    fas, fps = plan.ready
    a = Card(PROJECT, fas.template_name, "10:00 - 14:00")
    b = Card(PROJECT, fps.template_name, "16:00 - 20:00")
    assert verify_after_add([a], [a, b], fps) == ""
    assert verify_after_add([a], [b], fps)  # previous card vanished
    assert verify_after_add([a], [a, b, b], fps)  # duplicated
    assert classify_cell(fps, [a], [fas]).action == "ADD_ON_ANCHOR"
    assert classify_cell(fps, [a], []).action == "CONFLICT"  # FAS not part of the approved plan


# --- approval / export --------------------------------------------------------------------------------

def test_digest_changes_with_any_input() -> None:
    base = dict(workbook_sha="w", sheet="s", year=2026, directory=None, aliases=[], rules=DEFAULT_DATE_RULES,
                label_overrides={}, company_id="sel_244537", selected_keys=["k1"])
    digest = inputs_digest(**base)
    assert digest == inputs_digest(**base)
    for change in ({"aliases": [Alias("a", "1", "A")]}, {"selected_keys": ["k1", "k2"]}, {"workbook_sha": "x"},
                   {"label_overrides": {"NAS": "x"}}):
        assert inputs_digest(**{**base, **change}) != digest
    approval = freeze(digest, "sel_244537", ["k1"], [])
    assert approval_valid(approval, digest, "sel_244537")
    assert not approval_valid(approval, inputs_digest(**{**base, "workbook_sha": "x"}), "sel_244537")


def test_exports_escape_formula_injection() -> None:
    assert escape_cell("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert escape_cell("@SUM(A1)") == "'@SUM(A1)" and escape_cell("10:00") == "10:00" and escape_cell(5) == 5
    frame = pd.DataFrame({"Name": ["=1+1", "Alice"], "n": [1, 2]})
    assert b"'=1+1" in to_csv(frame)
    sheet = openpyxl.load_workbook(io.BytesIO(to_xlsx({"Report": frame})))["Report"]
    assert sheet["A2"].value == "'=1+1" and sheet["A2"].data_type == "s"


def test_names_marked_not_in_quickhr_do_not_hold_back_other_half_shifts() -> None:
    from QuickHR.roster_importer.identity import Alias
    from tests.quickhr_helpers import plan_for

    # Alice works a half shift on 20 Dec; "Newbie Person" (not in QuickHR) works the same date.
    _, plan = plan_for({"F5": "Alice Example", "F6": "Newbie Person"})
    assert any("UNRESOLVED_SAME_DATE" in r.reason for r in plan.review)  # unknown name: Alice is held back
    assert not plan.ready

    _, marked = plan_for({"F5": "Alice Example", "F6": "Newbie Person"},
                         aliases=[Alias("Newbie Person", "NOT IN QUICKHR")])
    assert not any("UNRESOLVED_SAME_DATE" in r.reason for r in marked.review)
    assert [a.matched_name for a in marked.ready] == ["Alice Example"]
    newbie = [r for r in marked.review if r.names == ("Newbie Person",)]
    assert newbie and newbie[0].category == "NOT_IN_QUICKHR" and "not in QuickHR" in newbie[0].reason


def test_with_an_employee_map_only_mapped_names_are_used() -> None:
    from QuickHR.roster_importer.identity import Alias, Resolver
    from QuickHR.roster_importer.planner import build_plan
    from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES
    from tests.quickhr_helpers import COMPANY, directory, plan_for

    # Bala is in the QuickHR staff list but not in the map; "Newbie Person" is in neither.
    parsed, _ = plan_for({"F5": "Alice Example", "F6": "Newbie Person", "F7": "Bala Sample"})
    resolver = Resolver(directory(), [Alias("Alice Example", "SYN_001")], map_only=True)
    plan = build_plan(parsed, resolver, DEFAULT_DATE_RULES, {}, COMPANY)
    assert [a.matched_name for a in plan.ready] == ["Alice Example"]  # not held back by the unmapped names
    skipped = {r.names[0]: r for r in plan.review if r.category == "NOT_MAPPED"}
    assert set(skipped) == {"Newbie Person", "Bala Sample"}  # Bala is not matched by name either
    assert all("not in the Employee Map" in r.reason for r in skipped.values())


def test_shifts_are_done_one_person_at_a_time() -> None:
    # Bala's first shift is the earliest date, but all of Alice's shifts come first (A to Z), each person by date.
    _, plan = plan_for({"F5": "Bala Sample", "F6": "Bala Sample", "G5": "Alice Example", "G6": "Alice Example",
                        "N5": "Bala Sample", "N6": "Bala Sample", "N7": "Alice Example", "N8": "Alice Example"})
    assert [(a.matched_name, a.day.isoformat()) for a in plan.ready] == [
        ("Alice Example", "2026-12-21"), ("Alice Example", "2026-12-28"),
        ("Bala Sample", "2026-12-20"), ("Bala Sample", "2026-12-28")]


def test_a_shift_renamed_in_quickhr_is_looked_for_by_its_new_name() -> None:
    from QuickHR.roster_importer.approval import inputs_digest

    _, plan = plan_for({"F5": "Alice Example"}, shift_names={"NAS": "GBTB-NORMAL-( 10am to 4pm )"})
    (item,) = plan.ready
    assert item.code == "NAS" and (item.start, item.end) == ("10:00", "16:00")  # times never change
    assert item.template_name == "GBTB-NORMAL-( 10am to 4pm )"
    assert item.label == "Pjt - Bokseng (gbtb) - GBTB-NORMAL-( 10am to 4pm )"
    _, usual = plan_for({"F5": "Alice Example"})
    assert usual.ready[0].template_name == "GBTB-NORMAL-AM" and usual.ready[0].key == item.key
    digest = lambda names: inputs_digest("w", "s", 2026, None, [], {}, {}, "c", [item.key], names)  # noqa: E731
    assert digest({"NAS": "x"}) != digest(None)  # renaming asks for the confirmation again


def test_the_download_zip_has_the_app_but_never_logins_or_staff_data(tmp_path) -> None:
    import io
    import zipfile

    from QuickHR.roster_importer.bundle import build_zip, tracked_files

    for rel, text in {"app.py": "x", "Start QuickHR.bat": "a\nb\n", "Start QuickHR.command": "#!/bin/bash\n",
                      ".streamlit/secrets.toml": "QUICKHR_PASSWORD = 'no'", ".streamlit/config.toml": "[x]",
                      ".quickhr_local/staff.csv": "id,name", "archive/old.md": "old", "tests/t.py": "t",
                      ".env": "SECRET=1"}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    files = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file())
    with zipfile.ZipFile(io.BytesIO(build_zip(tmp_path, files))) as z:
        names = set(z.namelist())
        assert names == {"QuickHR-Importer/app.py", "QuickHR-Importer/Start QuickHR.bat",
                         "QuickHR-Importer/Start QuickHR.command", "QuickHR-Importer/.streamlit/config.toml"}
        assert z.read("QuickHR-Importer/Start QuickHR.bat") == b"a\r\nb\r\n"
        assert (z.getinfo("QuickHR-Importer/Start QuickHR.command").external_attr >> 16) & 0o777 == 0o755
    real = tracked_files()  # the real repository: launchers in, no secrets
    assert "Start QuickHR.bat" in real and "Start QuickHR.command" in real
    assert not any(p.endswith("secrets.toml") or p.startswith(".quickhr_local/") for p in real)
