"""Read-only parsing of one roster worksheet into source slots.

The workbook is opened from bytes in memory and never written. Only the chosen
worksheet is read; other tabs (My Shifts, Special Days, weekly tabs, Shift List)
repeat the same people and are never imported.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import openpyxl
from openpyxl.utils import get_column_letter

from .rules import Period, Role
from .text import clean, label_key

DEFAULT_SHEET = "Roster Dec 2026"
DEFAULT_SHEET_INDEX = 1

MARKERS = {"", "n/a", "na", "not required", "open", "open slot", "rehearsal", "tbc", "-", "0", "nil", "none"}
_ERROR_VALUES = {"#n/a", "#ref!", "#value!", "#div/0!", "#name?", "#num!", "#null!", "#spill!", "#calc!"}
_MULTI_PERSON = re.compile(r"\n|;|&|\+|\||\s/\s|\band\b", re.IGNORECASE)

_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_HEADER_TEXT = re.compile(r"^(?P<wd>[a-z]{3})[a-z]*,?\s+(?P<day>\d{1,2})\s+(?P<mon>[a-z]{3})[a-z]*(?:\s+(?P<year>\d{4}))?$")
_TIME = re.compile(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)")
_DATE_HINT = re.compile(r"(\d{1,2})\s+([a-z]{3})[a-z]*\s*:")

# station base -> (role, allowed numbers or None for "any 1-9")
_STATIONS: dict[str, tuple[Role, range | None]] = {
    "totoro": (Role.NORMAL, None),
    "cat bus": (Role.NORMAL, None),
    "no face counter": (Role.NORMAL, None),
    "no face blessing": (Role.MASCOT, None),
    "kiki bakery": (Role.NORMAL, None),
    "kiki broom": (Role.NORMAL, None),
    "foh": (Role.NORMAL, range(1, 6)),
    "mei house": (Role.NORMAL, None),
    "nausicaa": (Role.NORMAL, None),
    "ponyo": (Role.NORMAL, None),
    "bathhouse": (Role.NORMAL, None),
    "kamaji": (Role.NORMAL, None),
    "sun room": (Role.NORMAL, None),
    "floater": (Role.NORMAL, range(1, 6)),  # 1-2 normal, 3-5 short floater
}
_STATION_LINE = re.compile(r"^(?P<base>[a-z][a-z ]*?)\s*-?\s*(?P<num>\d+)?$")
_SUMMARY_PREFIXES = ("open slot", "full shift", "standby", "on leave", "leave", "notes", "remarks", "total", "summary")

# Row-number expectations for the reference December 2026 layout only.
REFERENCE_ROWS = {
    "team_lead": 4,
    "stations": range(5, 49),
    "mascot": (9, 10),
    "floater_normal": range(39, 43),
    "floater_short": range(43, 49),
}


@dataclass(frozen=True)
class RowKind:
    kind: str  # STATION, TEAM_LEAD, TEAM_ON_DUTY, DAY_NOTES, SUMMARY, BLANK, UNKNOWN
    role: Role | None = None
    station: str = ""
    period: Period | None = None
    date_hint: str = ""  # e.g. "19 dec" from "(19 Dec: 10am - 2pm)"
    reason: str = ""


@dataclass(frozen=True)
class SourceSlot:
    cell: str
    row: int
    column: int
    day: date
    raw_name: str  # exactly as in the cell
    role: Role
    period: Period
    station: str
    slot_label: str


@dataclass(frozen=True)
class CellIssue:
    cell: str
    day: date | None
    category: str  # EXCLUDED, QUARANTINED, LAYOUT
    value: str
    reason: str


@dataclass
class ParsedSheet:
    sheet_name: str
    year: int | None
    dates: list[date] = field(default_factory=list)
    date_columns: dict[date, int] = field(default_factory=dict)
    detected_range: str = ""
    slots: list[SourceSlot] = field(default_factory=list)
    issues: list[CellIssue] = field(default_factory=list)
    team_on_duty: dict[date, str] = field(default_factory=dict)
    day_notes: dict[date, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)  # parser-level notes (rollover, cached formulas)

    def by_category(self, category: str) -> list[CellIssue]:
        return [i for i in self.issues if i.category == category]

    @property
    def blocking_layout(self) -> bool:
        return any(i.category == "LAYOUT" for i in self.issues)


def list_sheets(data: bytes) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def default_sheet(names: list[str]) -> str | None:
    """Exact name first; otherwise the second tab only if its name looks like a roster."""
    if DEFAULT_SHEET in names:
        return DEFAULT_SHEET
    if len(names) > DEFAULT_SHEET_INDEX and names[DEFAULT_SHEET_INDEX].casefold().startswith("roster"):
        return names[DEFAULT_SHEET_INDEX]
    return None


def year_from_sheet_name(name: str) -> int | None:
    match = re.search(r"\b(20\d{2})\b", name)
    return int(match.group(1)) if match else None


def classify_label(label: object) -> RowKind:
    if label is None or (isinstance(label, str) and not clean(label)):
        return RowKind("BLANK")
    if not isinstance(label, str):
        return RowKind("UNKNOWN", reason=f"non-text slot label {label!r}")
    lines = [label_key(line) for line in label.replace("\r", "\n").split("\n") if clean(line)]
    head = lines[0]
    timing = " ".join(lines[1:])
    if head.startswith("team on duty"):
        return RowKind("TEAM_ON_DUTY")
    if head.startswith("day timings") or "special arrangement" in head or head.startswith("daily exception"):
        return RowKind("DAY_NOTES")
    if head in ("team lead", "team leader"):
        return RowKind("TEAM_LEAD", Role.TEAM_LEAD, "Team Lead", Period.FULL)
    if head.startswith(_SUMMARY_PREFIXES):
        return RowKind("SUMMARY", reason=f"summary row '{clean(label.splitlines()[0])}'")

    # A timing in parentheses may share the first line, e.g. "Totoro 1 (10am - 4pm)".
    if "(" in head:
        head, _, rest = head.partition("(")
        head, timing = head.strip(), f"({rest} {timing}".strip()
    match = _STATION_LINE.match(head)
    if not match or match.group("base").strip() not in _STATIONS:
        return RowKind("UNKNOWN", reason=f"unrecognised slot '{clean(label)}'")
    base = match.group("base").strip()
    number = int(match.group("num")) if match.group("num") else None
    role, allowed = _STATIONS[base]
    if allowed is not None and number not in allowed:
        return RowKind("UNKNOWN", reason=f"unrecognised position '{clean(label)}'")
    if allowed is None and number is not None and not 1 <= number <= 9:
        return RowKind("UNKNOWN", reason=f"unrecognised position '{clean(label)}'")
    if base == "floater" and number is not None and number >= 3:
        role = Role.FLOATER_SHORT
    station = ("FOH" if base == "foh" else base.title()) + (f" {number}" if number is not None else "")
    if base == "no face blessing":
        station = "No Face Blessing" + (f" {number}" if number is not None else "")

    times = _TIME.findall(timing)
    if len(times) != 2:
        return RowKind("UNKNOWN", role, station, reason=f"no AM/PM timing line in '{clean(label)}'")
    start_hour = int(times[0][0]) % 12 + (12 if times[0][2] == "pm" else 0)
    hint = _DATE_HINT.search(timing)
    return RowKind(
        "STATION",
        role,
        station,
        Period.AM if start_hour < 12 else Period.PM,
        date_hint=f"{int(hint.group(1))} {hint.group(2)}" if hint else "",
    )


def _parse_header(value: object, year: int | None, previous: date | None) -> tuple[date | None, str, bool]:
    """Return (date, problem, rolled_over)."""
    if isinstance(value, datetime):
        return value.date(), "", False
    if isinstance(value, date):
        return value, "", False
    if not isinstance(value, str):
        return None, f"unexpected header value {value!r}", False
    match = _HEADER_TEXT.match(label_key(value))
    if not match or match.group("wd") not in _WEEKDAYS or match.group("mon") not in _MONTHS:
        return None, f"unreadable date header '{clean(value)}'", False
    month = _MONTHS.index(match.group("mon")) + 1
    rolled = False
    if match.group("year"):
        y = int(match.group("year"))
    elif year is None:
        return None, "no year: the sheet name has no year and none was supplied", False
    else:
        y = year
        if previous is not None and month < previous.month:
            y = previous.year + 1  # explicit Dec -> Jan rollover
            rolled = True
        elif previous is not None:
            y = previous.year
    try:
        parsed = date(y, month, int(match.group("day")))
    except ValueError:
        return None, f"invalid date '{clean(value)}'", False
    if _WEEKDAYS[parsed.weekday()] != match.group("wd"):
        return None, f"weekday mismatch: '{clean(value)}' is a {parsed:%A}", False
    return parsed, "", rolled


def _describe(value: object) -> str:
    text = clean(str(value)) if value is not None else ""
    return text if len(text) <= 120 else text[:117] + "..."


def parse_workbook(data: bytes, sheet_name: str, year: int | None = None) -> ParsedSheet:
    """Parse one worksheet. ``year`` overrides the year taken from the sheet name."""
    formulas_wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    values_wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    if sheet_name not in values_wb.sheetnames:
        raise KeyError(f"Worksheet {sheet_name!r} not found")
    ws_f = formulas_wb[sheet_name]
    ws = values_wb[sheet_name]
    year = year or year_from_sheet_name(sheet_name)
    result = ParsedSheet(sheet_name=sheet_name, year=year)

    def value_at(row: int, col: int) -> tuple[object, str]:
        """Cached value, plus a problem when a formula has no cached result."""
        value = ws.cell(row, col).value
        if ws_f.cell(row, col).data_type == "f":
            if value is None:
                return None, "formula without a cached value (open and save the file in Excel)"
            result.notes.append(f"{ws.cell(row, col).coordinate} uses a formula; its cached value was read")
        return value, ""

    if label_key(str(ws.cell(1, 1).value or "")) != "slot":
        result.issues.append(CellIssue("A1", None, "LAYOUT", _describe(ws.cell(1, 1).value), "A1 should read 'Slot'"))

    # --- date header -----------------------------------------------------------------------------
    previous: date | None = None
    seen: dict[date, int] = {}
    bad_columns: dict[int, str] = {}
    for col in range(2, ws.max_column + 1):
        raw, problem = value_at(1, col)
        letter = get_column_letter(col)
        if raw is None or (isinstance(raw, str) and not clean(raw)):
            if not problem:
                has_data = any(
                    ws.cell(r, col).value not in (None, "") for r in range(4, ws.max_row + 1)
                )
                if has_data:
                    bad_columns[col] = "data under a blank date header"
                continue
        parsed, problem2, rolled = (None, problem, False) if problem else _parse_header(raw, year, previous)
        if parsed is None:
            bad_columns[col] = problem2
            result.issues.append(CellIssue(f"{letter}1", None, "LAYOUT", _describe(raw), problem2))
            continue
        if rolled:
            result.notes.append(f"Year rollover at {letter}1: {parsed.isoformat()}")
        if parsed in seen:
            bad_columns[col] = f"duplicate date {parsed.isoformat()}"
            bad_columns[seen[parsed]] = f"duplicate date {parsed.isoformat()}"
            result.issues.append(CellIssue(f"{letter}1", parsed, "LAYOUT", _describe(raw), "duplicate date"))
            continue
        seen[parsed] = col
        previous = parsed
    for d, col in seen.items():
        if col not in bad_columns:
            result.date_columns[d] = col
    result.dates = sorted(result.date_columns)
    if result.dates:
        cols = sorted(result.date_columns.values())
        result.detected_range = f"A1:{get_column_letter(cols[-1])}{ws.max_row}"

    # --- merged cells in the assignment area are rejected, never filled down ----------------------
    merged_cells: set[tuple[int, int]] = set()
    for merged in ws.merged_cells.ranges:
        if merged.max_row >= 4 and merged.max_col >= 2:
            for r in range(max(merged.min_row, 4), merged.max_row + 1):
                for c in range(max(merged.min_col, 2), merged.max_col + 1):
                    merged_cells.add((r, c))
    col_to_date = {col: d for d, col in result.date_columns.items()}

    # --- rows ------------------------------------------------------------------------------------
    station_rows: dict[tuple[Role, str], list[tuple[int, Period]]] = {}
    reference = sheet_name == DEFAULT_SHEET
    for row in range(2, ws.max_row + 1):
        label = ws.cell(row, 1).value
        kind = classify_label(label)
        if kind.kind == "TEAM_ON_DUTY":
            for col, d in col_to_date.items():
                if ws.cell(row, col).value not in (None, ""):
                    result.team_on_duty[d] = clean(str(ws.cell(row, col).value))
            continue
        if kind.kind == "DAY_NOTES":
            for col, d in col_to_date.items():
                if ws.cell(row, col).value not in (None, ""):
                    result.day_notes[d] = str(ws.cell(row, col).value).strip()
            continue
        if kind.kind == "BLANK":
            stray = [c for c in col_to_date if ws.cell(row, c).value not in (None, "")]
            for col in stray:
                result.issues.append(
                    CellIssue(ws.cell(row, col).coordinate, col_to_date[col], "QUARANTINED",
                              _describe(ws.cell(row, col).value), "value in a row without a slot label")
                )
            continue
        if kind.kind == "SUMMARY":
            filled = sum(1 for c in col_to_date if ws.cell(row, c).value not in (None, ""))
            if filled:
                result.issues.append(CellIssue(f"A{row}", None, "EXCLUDED", _describe(label), f"{kind.reason}: {filled} cells not imported"))
            continue
        if kind.kind == "UNKNOWN":
            filled = [c for c in col_to_date if ws.cell(row, c).value not in (None, "")]
            result.issues.append(CellIssue(f"A{row}", None, "QUARANTINED", _describe(label),
                                           f"{kind.reason}; {len(filled)} cells need manual review"))
            continue

        if reference:
            problem = _reference_row_problem(row, kind)
            if problem:
                result.issues.append(CellIssue(f"A{row}", None, "LAYOUT", _describe(label), problem))
                continue
        if kind.kind == "STATION":
            station_rows.setdefault((kind.role, kind.station), []).append((row, kind.period))

        for col, d in sorted(col_to_date.items()):
            coord = ws.cell(row, col).coordinate
            value, problem = value_at(row, col)
            if (row, col) in merged_cells:
                result.issues.append(CellIssue(coord, d, "QUARANTINED", _describe(value), "merged cell in the assignment area"))
                continue
            if problem:
                result.issues.append(CellIssue(coord, d, "QUARANTINED", "", problem))
                continue
            name, why, category = _cell_name(value)
            if name is None:
                if category:
                    result.issues.append(CellIssue(coord, d, category, _describe(value), why))
                continue
            if kind.date_hint and f"{d.day} {_MONTHS[d.month - 1]}" != kind.date_hint:
                result.issues.append(CellIssue(coord, d, "QUARANTINED", _describe(value),
                                               f"slot label is for {kind.date_hint} but the column is {d.isoformat()}"))
                continue
            result.slots.append(SourceSlot(coord, row, col, d, name, kind.role, kind.period, kind.station, clean(str(label))))

    # --- AM then PM pairs per station --------------------------------------------------------------
    bad_rows: set[int] = set()
    for (role, station), rows in station_rows.items():
        periods = [p for _, p in rows]
        adjacent = len(rows) == 2 and rows[1][0] == rows[0][0] + 1
        if periods != [Period.AM, Period.PM] or not adjacent:
            row_list = ", ".join(str(r) for r, _ in rows)
            result.issues.append(CellIssue(f"A{rows[0][0]}", None, "LAYOUT", station,
                                           f"expected one AM row followed by one PM row; found rows {row_list}"))
            bad_rows.update(r for r, _ in rows)
    if bad_rows:
        for slot in [s for s in result.slots if s.row in bad_rows]:
            result.issues.append(CellIssue(slot.cell, slot.day, "QUARANTINED", slot.raw_name, "station row failed AM/PM pair validation"))
        result.slots = [s for s in result.slots if s.row not in bad_rows]

    # Columns with bad headers: report any names below them as quarantined.
    for col, reason in bad_columns.items():
        for row in range(4, ws.max_row + 1):
            value = ws.cell(row, col).value
            if isinstance(value, str) and clean(value) and clean(value).casefold() not in MARKERS:
                result.issues.append(CellIssue(ws.cell(row, col).coordinate, None, "QUARANTINED", _describe(value), reason))
    formulas_wb.close()
    values_wb.close()
    return result


def _reference_row_problem(row: int, kind: RowKind) -> str:
    rows = REFERENCE_ROWS
    if kind.kind == "TEAM_LEAD":
        return "" if row == rows["team_lead"] else f"team lead expected on row {rows['team_lead']}"
    if row not in rows["stations"]:
        return f"station row {row} is outside the expected rows 5–48"
    expected_period = Period.AM if row % 2 == 1 else Period.PM
    if kind.period is not expected_period:
        return f"row {row} should be {expected_period.value}"
    if row in rows["mascot"]:
        expected_role = Role.MASCOT
    elif row in rows["floater_short"]:
        expected_role = Role.FLOATER_SHORT
    else:
        expected_role = Role.NORMAL
    if kind.role is not expected_role:
        return f"row {row} should be a {expected_role.value} slot"
    if row in rows["floater_normal"] and not kind.station.startswith("Floater"):
        return f"row {row} should be Floater 1 or 2"
    return ""


def _cell_name(value: object) -> tuple[str | None, str, str]:
    """(name, reason, category). name None with empty category means a silent blank."""
    if value is None:
        return None, "", ""
    if isinstance(value, bool):
        return None, "boolean value", "QUARANTINED"
    if isinstance(value, (int, float)):
        if value == 0:
            return None, "zero marker", "EXCLUDED"
        return None, "number where a name was expected", "QUARANTINED"
    if isinstance(value, (datetime, date)):
        return None, "date where a name was expected", "QUARANTINED"
    raw = str(value)
    text = clean(raw)
    lowered = text.casefold()
    if not text:
        return None, "", ""
    if lowered in MARKERS:
        return None, f"marker '{text}'", "EXCLUDED"
    if lowered in _ERROR_VALUES or lowered.startswith("#"):
        return None, "spreadsheet error value", "QUARANTINED"
    if _MULTI_PERSON.search(raw.strip()):
        return None, "possible multi-person cell (not split automatically)", "QUARANTINED"
    # Commas are kept: "Tan Wei Xuan, Ariel" is one person.
    return raw.strip(), "", ""
