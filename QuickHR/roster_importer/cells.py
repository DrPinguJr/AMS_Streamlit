"""Pure decisions about what QuickHR shows: existing cards, week headings and the Add popup.

Kept free of Selenium so the safety rules are unit-tested directly.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .planner import PlannedAssignment
from .templates import PROJECT
from .text import key

_TIME = re.compile(r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", re.IGNORECASE)


def to_hhmm(text: str) -> str | None:
    match = _TIME.search(text or "")
    if not match:
        return None
    hour, minute, suffix = int(match.group(1)), int(match.group(2)), (match.group(3) or "").lower()
    if suffix == "pm" and hour != 12:
        hour += 12
    if suffix == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def parse_hours(text: str) -> tuple[str, str] | None:
    found = list(_TIME.finditer(text or ""))
    if len(found) != 2:
        return None
    start, end = to_hhmm(found[0].group(0)), to_hhmm(found[1].group(0))
    return (start, end) if start and end else None


@dataclass(frozen=True)
class Card:
    project: str
    shift: str
    hours_text: str

    @property
    def hours(self) -> tuple[str, str] | None:
        return parse_hours(self.hours_text)

    @property
    def readable(self) -> bool:
        return bool(key(self.project)) and bool(key(self.shift)) and self.hours is not None

    @property
    def signature(self) -> tuple[str, str, str]:
        return (key(self.project), key(self.shift), key(self.hours_text))

    def is_exactly(self, item: PlannedAssignment) -> bool:
        return self.same_template(item) and self.hours == (item.start, item.end)

    def same_template(self, item: PlannedAssignment) -> bool:
        return key(self.project) == key(PROJECT) and key(self.shift) == key(item.template_name)


@dataclass(frozen=True)
class CellDecision:
    action: str  # SKIP_EXISTING, ADD_EMPTY, ADD_ON_ANCHOR, CONFLICT
    reason: str = ""
    anchor: int | None = None  # index of the card used as the hover anchor


def _overlaps(a: tuple[str, str], b: tuple[str, str]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def classify_cell(item: PlannedAssignment, cards: list[Card], siblings: list[PlannedAssignment],
                  add_anyway: bool = False) -> CellDecision:
    """Decide what to do in one employee/date cell. ``siblings`` are the other approved items for that cell.

    ``add_anyway``: existing shifts (often placeholders) never block; the new shift is added next to
    them and nothing existing is edited or deleted. The same shift already there (e.g. from an earlier
    run of the same roster) is skipped, so running a file again only adds what is missing.
    """
    if not cards:
        return CellDecision("ADD_EMPTY")
    if add_anyway:
        if any(c.is_exactly(item) for c in cards):
            return CellDecision("SKIP_EXISTING", "this shift is already there (added earlier)")
        return CellDecision("ADD_ON_ANCHOR", f"added next to {len(cards)} existing shift(s)", anchor=0)
    for i, card in enumerate(cards):
        if not card.readable:
            return CellDecision("CONFLICT", f"card {i + 1} is a placeholder or unreadable "
                                            f"({card.project!r}, {card.shift!r}, {card.hours_text!r})")
    exact = [c for c in cards if c.is_exactly(item)]
    if len(exact) == 1:
        return CellDecision("SKIP_EXISTING", "identical card already present")
    if len(exact) > 1:
        return CellDecision("CONFLICT", f"{len(exact)} identical cards already present")
    changed = [c for c in cards if c.same_template(item)]
    if changed:
        return CellDecision("CONFLICT", f"existing {item.template_name} card has different hours "
                                        f"({changed[0].hours_text}); possibly edited manually, not overwritten")
    mine = (item.start, item.end)
    for card in cards:
        if not any(card.is_exactly(s) for s in siblings):
            return CellDecision("CONFLICT", f"unexpected existing duty: {card.shift} {card.hours_text}")
        if _overlaps(card.hours, mine):
            return CellDecision("CONFLICT", f"overlaps existing {card.shift} {card.hours_text}")
    return CellDecision("ADD_ON_ANCHOR", "compatible planned duty already present", anchor=0)


def verify_after_add(before: list[Card], after: list[Card], item: PlannedAssignment) -> str:
    """'' when the previous cards remain and the new assignment appears exactly once."""
    remaining = list(after)
    for card in before:
        match = next((i for i, c in enumerate(remaining) if c.signature == card.signature), None)
        if match is None:
            return f"previous card missing after save: {card.shift} {card.hours_text}"
        remaining.pop(match)
    new = [c for c in remaining if c.is_exactly(item)]
    if len(new) != 1 or len(remaining) != 1:
        return f"expected exactly one new {item.template_name} {item.start}-{item.end} card, found {len(new)} (+{len(remaining) - len(new)} other)"
    return ""


# --- week headings --------------------------------------------------------------------------------

def parse_picker_date(value: str) -> date:
    return datetime.strptime(" ".join(value.split()), "%d %b %Y").date()


def _map_columns(start: date, headings: list[str]) -> dict[date, int]:
    mapping: dict[date, int] = {}
    for offset, heading in enumerate(headings):
        day = start + timedelta(days=offset)
        text = key(heading)
        if not re.search(rf"(?<!\d)0?{day.day}(?!\d)", text) or day.strftime("%a").casefold() not in text:
            raise ValueError(f"heading {heading!r} does not match {day:%a %d %b %Y}")
        mapping[day] = offset
    return mapping


def map_week(picker_value: str, headings: list[str]) -> dict[date, int]:
    """Map the seven day columns to full dates, or raise. Never assumes a fixed weekday column."""
    start = parse_picker_date(picker_value)
    if len(headings) != 7:
        raise ValueError(f"expected 7 day headings, found {len(headings)}")
    return _map_columns(start, headings)


def map_month(picker_value: str, headings: list[str]) -> dict[date, int]:
    """Month View: map every day column of the month shown (picker reads e.g. "Dec 2026"), or raise."""
    first = datetime.strptime(" ".join(picker_value.split()), "%b %Y").date()
    days = calendar.monthrange(first.year, first.month)[1]
    if len(headings) != days:
        raise ValueError(f"expected {days} day headings for {first:%b %Y}, found {len(headings)}")
    return _map_columns(first, headings)


# --- popup ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PopupState:
    heading: str = ""
    selected_label: str = ""
    in_time: str = ""
    out_time: str = ""
    break_value: str = ""
    supervisor: str = ""
    notifications_checked: bool | None = None
    assign_available: bool = False
    extra: dict = field(default_factory=dict)


def expected_heading(name: str, day: date) -> str:
    return f"{name} Schedule for {day:%a, %d %b}"


def popup_problems(state: PopupState, item: PlannedAssignment, name: str | None = None) -> list[str]:
    """``name`` is the QuickHR display name; defaults to the planned matched name."""
    problems = []
    name = item.matched_name if name is None else name
    if not name:
        problems.append("QuickHR name for this staff ID is unknown")
    elif key(state.heading) != key(expected_heading(name, item.day)):
        problems.append(f"popup heading {state.heading!r} is not {expected_heading(name, item.day)!r}")
    if key(state.selected_label) != key(item.label):
        problems.append(f"selected template {state.selected_label!r} is not {item.label!r}")
    if to_hhmm(state.in_time) != item.start or to_hhmm(state.out_time) != item.end:
        problems.append(f"popup times {state.in_time}-{state.out_time} are not {item.start}-{item.end}")
    if state.notifications_checked is None:
        problems.append("Send Notifications checkbox not found")
    elif state.notifications_checked:
        problems.append("Send Notifications is ticked; stopped for review (not changed automatically)")
    if not state.assign_available:
        problems.append("Assign button not available")
    return problems
