"""Workbook contract: sheet choice, dates, markers, quarantine and layout validation."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime

import pytest

from QuickHR.roster_importer.parser import classify_label, default_sheet, list_sheets, parse_workbook
from QuickHR.roster_importer.rules import Period, Role
from QuickHR.roster_importer.synthetic import build_roster, reference_labels


def parse(cells=None, **kwargs):
    return parse_workbook(build_roster(cells, **kwargs), kwargs.get("sheet_name", "Roster Dec 2026"))


def issues(parsed, category):
    return {i.cell: i.reason for i in parsed.issues if i.category == category}


def test_default_sheet_is_the_exact_roster_tab_and_other_tabs_are_ignored() -> None:
    data = build_roster({"F5": "Alice Example"})
    names = list_sheets(data)
    assert names == ["My Shifts", "Roster Dec 2026", "Shift List"]
    assert default_sheet(names) == "Roster Dec 2026"
    parsed = parse_workbook(data, "Roster Dec 2026")
    assert [(s.cell, s.raw_name) for s in parsed.slots] == [("F5", "Alice Example")]


def test_default_sheet_never_guesses_a_non_roster_tab() -> None:
    assert default_sheet(["My Shifts", "Wk1 (14-20 Dec)"]) is None
    assert default_sheet(["My Shifts", "Roster Jan 2027", "Shift List"]) == "Roster Jan 2027"


def test_dates_from_text_with_sheet_year_and_weekday_check() -> None:
    parsed = parse()
    assert parsed.dates[0] == date(2026, 12, 16) and parsed.dates[-1] == date(2026, 12, 31)
    assert len(parsed.dates) == 16 and parsed.detected_range.startswith("A1:Q")


def test_real_excel_dates_are_used() -> None:
    headers = [datetime(2026, 12, 20), datetime(2026, 12, 21)]
    parsed = parse({"B5": "Alice Example"}, headers=headers, days=2)
    assert parsed.dates == [date(2026, 12, 20), date(2026, 12, 21)]
    assert parsed.slots[0].day == date(2026, 12, 20)


def test_december_to_january_rollover_is_explicit() -> None:
    parsed = parse({"G5": "Alice Example"}, first=date(2026, 12, 28), days=7)
    assert parsed.dates[-1] == date(2027, 1, 3)
    assert parsed.slots[0].day == date(2027, 1, 2)
    assert any("rollover" in n for n in parsed.notes)


def test_weekday_mismatch_blocks_the_column() -> None:
    parsed = parse({"B5": "Alice Example"}, headers=["Thu 16 Dec", "Thu 17 Dec"], days=2)
    assert parsed.dates == [date(2026, 12, 17)]
    assert "weekday mismatch" in issues(parsed, "LAYOUT")["B1"]
    assert not parsed.slots
    assert "B5" in issues(parsed, "QUARANTINED")


def test_duplicate_dates_block_both_columns() -> None:
    parsed = parse({"B5": "Alice Example", "C5": "Bala Sample"}, headers=["Wed 16 Dec", "Wed 16 Dec", "Thu 17 Dec"], days=3)
    assert parsed.dates == [date(2026, 12, 17)]
    assert not parsed.slots


def test_missing_year_is_never_inferred() -> None:
    parsed = parse({"B5": "Alice Example"}, sheet_name="Roster")
    assert not parsed.dates and not parsed.slots
    assert any("no year" in i.reason for i in parsed.issues)


def test_markers_are_excluded_and_names_preserved() -> None:
    parsed = parse({"F5": "N/A", "F6": "NOT REQUIRED", "F7": "open", "F8": 0, "F9": "REHEARSAL",
                    "F11": "Tan Wei Xuan, Ariel", "F12": "Seow Test (Robert)", "F13": "  Alice Example "})
    assert {s.raw_name for s in parsed.slots} == {"Tan Wei Xuan, Ariel", "Seow Test (Robert)", "Alice Example"}
    excluded = issues(parsed, "EXCLUDED")
    assert {"F5", "F6", "F7", "F8", "F9"} <= set(excluded)


def test_multi_person_and_error_cells_are_quarantined() -> None:
    parsed = parse({"F5": "Alice & Bala", "F6": "Alice\nBala", "F7": "#REF!", "F8": "Alice; Bala", "F9": 42})
    assert not parsed.slots
    assert {"F5", "F6", "F7", "F8", "F9"} <= set(issues(parsed, "QUARANTINED"))


def test_merged_assignment_cells_are_rejected_not_filled_down() -> None:
    parsed = parse({"F5": "Alice Example"}, merges=["F5:F6"])
    assert not parsed.slots
    assert "merged" in issues(parsed, "QUARANTINED")["F5"]


def test_formula_without_cached_value_is_flagged() -> None:
    parsed = parse({"F5": '="Alice "&"Example"'})
    assert not parsed.slots
    assert "cached" in issues(parsed, "QUARANTINED")["F5"]


def test_formula_with_cached_value_is_read() -> None:
    # openpyxl cannot write cached results, so patch the sheet XML the way Excel saves it.
    data = build_roster({"F5": "cache-me"})
    source, target = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(target, "w") as out:
        for item in source.infolist():
            body = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet2.xml":
                body = re.sub(rb'<c r="F5"[^>]*>.*?</c>',
                              b'<c r="F5" t="str"><f>"Alice "&amp;"Example"</f><v>Alice Example</v></c>', body)
            out.writestr(item, body)
    parsed = parse_workbook(target.getvalue(), "Roster Dec 2026")
    assert [(s.cell, s.raw_name) for s in parsed.slots] == [("F5", "Alice Example")]
    assert any("cached value was read" in n for n in parsed.notes)


def test_summary_standby_and_leave_rows_are_excluded() -> None:
    parsed = parse({"F53": "Alice Example"})
    assert not parsed.slots
    reasons = " ".join(issues(parsed, "EXCLUDED").values())
    assert "Standby" in reasons and "On leave" in reasons


def test_short_floater_on_unexpected_date_is_quarantined() -> None:
    parsed = parse({"F43": "Evan Fixture"})  # Floater 3 label says 19 Dec, column is 20 Dec
    assert not parsed.slots
    assert "19 dec" in issues(parsed, "QUARANTINED")["F43"]


def test_unknown_station_row_needs_review() -> None:
    labels = reference_labels()
    labels[5] = "Mystery ride\n(10am - 4pm)"
    parsed = parse({"F5": "Alice Example"}, labels=labels)
    assert not [s for s in parsed.slots if s.row == 5]
    assert "unrecognised" in issues(parsed, "QUARANTINED")["A5"]


def test_reference_row_numbers_are_validated() -> None:
    labels = reference_labels()
    labels[9], labels[10] = "Totoro - 2\n(10am - 4pm)", "Totoro - 2\n(3pm - 9pm)"  # mascot rows replaced
    parsed = parse({"F9": "Alice Example"}, labels=labels)
    assert not parsed.slots
    assert "Mascot" in issues(parsed, "LAYOUT")["A9"]


def test_formatted_blank_rows_do_not_stop_parsing_on_other_layouts() -> None:
    labels = {1: "Slot", 4: "Team lead", 5: "Totoro 1\n(10am - 4pm)", 6: "Totoro 1\n(3pm - 9pm)",
              9: "Cat Bus 1 (10am - 4pm)", 10: "Cat Bus 1 (3pm - 9pm)"}
    parsed = parse({"B10": "Alice Example"}, labels=labels, sheet_name="Roster Jan 2027", first=date(2027, 1, 4),
                   days=2, fill_short_floaters_na=False)
    assert [(s.cell, s.station, s.period) for s in parsed.slots] == [("B10", "Cat Bus 1", Period.PM)]


def test_am_pm_pair_validation() -> None:
    labels = {1: "Slot", 4: "Team lead", 5: "Totoro 1\n(3pm - 9pm)", 6: "Totoro 1\n(10am - 4pm)"}
    parsed = parse({"B5": "Alice Example"}, labels=labels, sheet_name="Roster Jan 2027", first=date(2027, 1, 4), days=1,
                   fill_short_floaters_na=False)
    assert not parsed.slots
    assert any("AM row followed by one PM row" in i.reason for i in parsed.issues)


@pytest.mark.parametrize(
    ("label", "role", "station", "period"),
    [
        ("Totoro - 1\n(10am - 4pm)", Role.NORMAL, "Totoro 1", Period.AM),
        ("TOTORO – 1\n( 3pm – 9pm )", Role.NORMAL, "Totoro 1", Period.PM),
        ("No face blessing 1\n(10am - 4pm)", Role.MASCOT, "No Face Blessing 1", Period.AM),
        ("No face counter 1\n(3pm - 9pm)", Role.NORMAL, "No Face Counter 1", Period.PM),
        ("FOH - 5\n(3pm - 9pm)", Role.NORMAL, "FOH 5", Period.PM),
        ("FLOATER 2\n(10am - 4pm)", Role.NORMAL, "Floater 2", Period.AM),
        ("FLOATER 3\n(19 Dec: 4pm - 8pm)", Role.FLOATER_SHORT, "Floater 3", Period.PM),
        ("Team lead", Role.TEAM_LEAD, "Team Lead", Period.FULL),
    ],
)
def test_label_classification(label, role, station, period) -> None:
    kind = classify_label(label)
    assert (kind.role, kind.station, kind.period) == (role, station, period)


@pytest.mark.parametrize("label", ["FOH - 6\n(10am - 4pm)", "FLOATER 7\n(10am - 4pm)", "Totoro 1", "Gift shop 1\n(10am - 4pm)"])
def test_unknown_positions_need_review(label) -> None:
    assert classify_label(label).kind == "UNKNOWN"


def test_original_workbook_is_not_modified() -> None:
    data = build_roster({"F5": "Alice Example"})
    before = bytes(data)
    parse_workbook(data, "Roster Dec 2026")
    assert data == before
