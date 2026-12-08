"""Synthetic roster workbooks for tests and the bundled sample. No real staff data."""

from __future__ import annotations

import io
from datetime import date, timedelta

import openpyxl

STATIONS = (
    "Totoro - 1", "Cat Bus 1", "No face blessing 1", "No face counter 1", "Kiki Bakery 1", "Kiki Broom 1",
    "FOH - 1", "FOH - 2", "Mei House 1", "FOH - 3", "FOH - 4", "FOH - 5", "Nausicaa 1", "Ponyo 1",
    "Bathhouse 1", "Kamaji 1", "Sun room 1", "FLOATER 1", "FLOATER 2",
)
SHORT_FLOATERS = ("FLOATER 3", "FLOATER 4", "FLOATER 5")


def row_of(station: str, period: str) -> int:
    """Row number in the reference layout, e.g. row_of('Totoro - 1', 'AM') == 5."""
    if station in STATIONS:
        base = 5 + 2 * STATIONS.index(station)
    else:
        base = 43 + 2 * SHORT_FLOATERS.index(station)
    return base if period == "AM" else base + 1


def reference_labels() -> dict[int, str]:
    labels = {1: "Slot", 2: "Team on duty", 3: "Day timings / special arrangement", 4: "Team lead"}
    for station in STATIONS:
        labels[row_of(station, "AM")] = f"{station}\n(10am - 4pm)"
        labels[row_of(station, "PM")] = f"{station}\n(3pm - 9pm)"
    for station in SHORT_FLOATERS:
        labels[row_of(station, "AM")] = f"{station}\n(19 Dec: 10am - 2pm)"
        labels[row_of(station, "PM")] = f"{station}\n(19 Dec: 4pm - 8pm)"
    labels.update({50: "Open slots", 51: "Full shifts (FT + PT)", 52: "Standby part-timers", 53: "On leave"})
    return labels


def build_roster(
    cells: dict[str, object] | None = None,
    *,
    first: date = date(2026, 12, 16),
    days: int = 16,
    sheet_name: str = "Roster Dec 2026",
    header_format: str = "%a %d %b",
    headers: list[object] | None = None,
    labels: dict[int, str] | None = None,
    merges: list[str] = (),
    fill_short_floaters_na: bool = True,
) -> bytes:
    """Reference-layout workbook. ``cells`` maps coordinates (e.g. 'F5') to values."""
    wb = openpyxl.Workbook()
    wb.active.title = "My Shifts"
    wb["My Shifts"]["A1"] = "Duplicate view - must never be imported"
    wb["My Shifts"]["A2"] = "Alice Example"
    ws = wb.create_sheet(sheet_name)
    for row, label in (labels or reference_labels()).items():
        ws.cell(row, 1, label)
    headers = headers or [(first + timedelta(days=i)).strftime(header_format).replace(" 0", " ") for i in range(days)]
    for i, value in enumerate(headers):
        ws.cell(1, 2 + i, value)
        ws.cell(2, 2 + i, "Team A" if i % 2 == 0 else "Team B")
        ws.cell(3, 2 + i, "Standard: AM 10am–4pm / PM 3pm–9pm")
        ws.cell(50, 2 + i, 0)
        ws.cell(52, 2 + i, "Standby Person, Other Standby")
        if fill_short_floaters_na:
            for row in range(43, 49):
                ws.cell(row, 2 + i, "N/A")
    for coord, value in (cells or {}).items():
        ws[coord] = value
    for merged in merges:
        ws.merge_cells(merged)
    shift = wb.create_sheet("Shift List")
    shift.append(["Date", "Name"])
    shift.append([first, "Alice Example"])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


SAMPLE_DIRECTORY = (
    ("SYN_001", "Alice Example"), ("SYN_002", "Bala Sample"), ("SYN_003", "Chen Mei Test"),
    ("SYN_004", "Dewi Placeholder"), ("SYN_005", "Evan Fixture"), ("SYN_006", "Farah Demo"),
    ("SYN_007", "Gopal Mock"), ("SYN_008", "Tan Wei Test, Ariel"), ("SYN_009", "Lead One"),
    ("SYN_010", "Lead Two"),
)


def sample_cells() -> dict[str, object]:
    """A small fortnight covering the interesting rules with synthetic names."""
    cells: dict[str, object] = {}
    for col in "BCDEFGHIJKLMNOPQ":
        cells[f"{col}4"] = "Lead One" if col in "BDFHJLNP" else "Lead Two"
    for row in range(5, 43):
        cells[f"B{row}"] = "REHEARSAL"
    cells.update({
        "C5": "Alice Example", "C6": "Bala Sample", "C17": "Chen Mei Test",  # 17 Dec: FOH AM contradiction
        "E5": "Alice Example", "E6": "Alice Example",  # launch full day -> NSFS
        "E9": "Dewi Placeholder", "E10": "Dewi Placeholder",  # launch mascot both -> MSS
        "E43": "Evan Fixture", "E44": "Evan Fixture",  # Floater 3 both -> FAS + FPS
        "F5": "Alice Example", "F40": "Alice Example",  # Totoro AM + Floater 1 PM -> NFS
        "F9": "Dewi Placeholder", "F10": "Dewi Placeholder",  # MFS
        "G7": "Farah Demo", "G12": "Tan Wei Test, Ariel",
        "H11": "Gopal Mock", "H12": "Gopal Mock",  # No Face Counter both -> NFS
        "I5": "Unknown Visitor",  # unresolved
    })
    return cells
