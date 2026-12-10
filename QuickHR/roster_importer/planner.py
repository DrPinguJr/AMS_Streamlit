"""Group resolved slots by employee and date and build the complete plan.

Source slots, resolutions, planned assignments and execution results stay
separate. The whole plan is validated before any UI filter is applied.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .identity import Resolution, Resolver
from .parser import ParsedSheet, SourceSlot
from .rules import DateRule, DayKind, Duty, Period, decide_day, rule_for
from .templates import PROJECT, TEMPLATES, label_for

READY = "READY"
BLOCKED = "BLOCKED"


def assignment_key(company_id: str, staff_id: str, day: date, code: str) -> str:
    t = TEMPLATES[code]
    return "|".join((company_id, staff_id, day.isoformat(), PROJECT, t.full_code, t.start, t.end))


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True)
class PlannedAssignment:
    key: str
    company_id: str
    staff_id: str
    matched_name: str
    day: date
    role: str
    periods: tuple[str, ...]
    code: str
    label: str
    start: str
    end: str
    stations: tuple[str, ...]
    source_cells: tuple[str, ...]
    source_names: tuple[str, ...]
    day_kind: str
    flags: tuple[str, ...]
    reason: str
    status: str = READY
    name_checked: bool = True  # False: match by staff ID in QuickHR and use the name shown there
    shift_name: str = ""  # the template's name in QuickHR when the operator has renamed it ("" = the usual name)

    @property
    def template_code(self) -> str:
        return TEMPLATES[self.code].full_code if self.code else ""

    @property
    def template_name(self) -> str:
        return self.shift_name or (TEMPLATES[self.code].name if self.code else "")

    @property
    def manual_adjustment(self) -> bool:
        return "MANUAL_TIME_EDIT_REQUIRED" in self.flags

    @property
    def sort_key(self) -> tuple:
        # One person at a time (A to Z) within each month: Month View shows the whole month, and if a run stops
        # part-way it is clear which person it reached.
        return ((self.day.year, self.day.month), self.matched_name.casefold(), self.staff_id, self.day, self.start,
                self.code)


@dataclass(frozen=True)
class ReviewItem:
    category: str  # UNRESOLVED, AMBIGUOUS, INVALID_ALIAS, MANUAL_ONLY, CONFLICT
    day: date
    names: tuple[str, ...]
    staff_id: str
    matched_name: str
    stations: tuple[str, ...]
    source_cells: tuple[str, ...]
    reason: str
    suggestions: tuple[str, ...] = ()


@dataclass
class Plan:
    company_id: str
    assignments: list[PlannedAssignment] = field(default_factory=list)
    review: list[ReviewItem] = field(default_factory=list)
    resolutions: dict[str, Resolution] = field(default_factory=dict)  # raw name -> resolution

    @property
    def ready(self) -> list[PlannedAssignment]:
        return [a for a in self.assignments if a.status == READY]

    @property
    def manual_adjustments(self) -> list[PlannedAssignment]:
        return [a for a in self.assignments if a.manual_adjustment]

    def by_key(self) -> dict[str, PlannedAssignment]:
        return {a.key: a for a in self.assignments}


def build_plan(
    parsed: ParsedSheet,
    resolver: Resolver,
    rules: dict[str, DateRule],
    label_overrides: dict[str, str],
    company_id: str,
    shift_names: dict[str, str] | None = None,
) -> Plan:
    """``shift_names``: code -> template name, for templates renamed in QuickHR (times never change here)."""
    plan = Plan(company_id)
    groups: dict[tuple[str, date], list[tuple[SourceSlot, Resolution]]] = {}
    unresolved_dates: set[date] = set()

    # Resolve aliases before grouping.
    for slot in parsed.slots:
        resolution = plan.resolutions.get(slot.raw_name) or resolver.resolve(slot.raw_name)
        plan.resolutions[slot.raw_name] = resolution
        rule = rule_for(slot.day, rules)
        if rule.kind is DayKind.REHEARSAL_MANUAL_ONLY:
            plan.review.append(
                ReviewItem("MANUAL_ONLY", slot.day, (slot.raw_name,), resolution.staff_id, resolution.matched_name,
                           (slot.station,), (slot.cell,), "Rehearsal date: manual only. " + " ".join(rule.notes))
            )
            continue
        if not resolution.resolved:
            if resolution.status not in ("NOT_IN_QUICKHR", "NOT_MAPPED"):  # known not to be a mapped/QuickHR person
                unresolved_dates.add(slot.day)
            plan.review.append(
                ReviewItem(resolution.status, slot.day, (slot.raw_name,), "", "", (slot.station,), (slot.cell,),
                           resolution.reason, resolution.suggestions)
            )
            continue
        groups.setdefault((resolution.staff_id, slot.day), []).append((slot, resolution))

    for (staff_id, day), items in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        rule = rule_for(day, rules)
        slots = sorted((s for s, _ in items), key=lambda s: (s.row, s.column))
        matched = items[0][1].matched_name
        duties = [Duty(s.role, s.period, s.station, s.cell) for s in slots]
        decision = decide_day(duties, rule)
        cells = tuple(s.cell for s in slots)
        names = tuple(dict.fromkeys(s.raw_name for s in slots))
        stations = tuple(dict.fromkeys(s.station for s in slots))
        periods = tuple(dict.fromkeys(s.period.value for s in slots))
        roles = " + ".join(dict.fromkeys(s.role.value for s in slots))
        half_day = Period.FULL.value not in periods and len(periods) == 1

        blockers = list(decision.blockers)
        if not blockers and half_day and day in unresolved_dates:
            blockers.append(
                "UNRESOLVED_SAME_DATE: other names on this date are unresolved and may be this person; "
                "a half shift is not planned until every name on the date is resolved"
            )
        if blockers:
            plan.review.append(
                ReviewItem("CONFLICT", day, names, staff_id, matched, stations, cells, "; ".join(blockers))
            )
            plan.assignments.append(
                PlannedAssignment(
                    key=f"{company_id}|{staff_id}|{day.isoformat()}|BLOCKED|{','.join(cells)}",
                    company_id=company_id, staff_id=staff_id, matched_name=matched, day=day, role=roles,
                    periods=periods, code="", label="", start="", end="", stations=stations, source_cells=cells,
                    source_names=names, day_kind=rule.kind.value, flags=tuple(decision.flags),
                    reason="; ".join(blockers), status=BLOCKED,
                )
            )
            continue

        for code in decision.codes:
            template = TEMPLATES[code]
            renamed = (shift_names or {}).get(code, "").strip()
            label = label_for(code, label_overrides)
            if renamed and not (label_overrides or {}).get(code, "").strip():
                label = f"{PROJECT} - {renamed}"
            # Floater halves keep only their own source cells for traceability.
            own = slots
            if code in ("FAS", "FPS"):
                want = Period.AM if code == "FAS" else Period.PM
                own = [s for s in slots if s.period is want]
            plan.assignments.append(
                PlannedAssignment(
                    key=assignment_key(company_id, staff_id, day, code),
                    company_id=company_id, staff_id=staff_id, matched_name=matched, day=day, role=roles,
                    periods=tuple(dict.fromkeys(s.period.value for s in own)), code=code,
                    label=label, start=template.start, end=template.end,
                    stations=tuple(dict.fromkeys(s.station for s in own)), source_cells=tuple(s.cell for s in own),
                    source_names=tuple(dict.fromkeys(s.raw_name for s in own)), day_kind=rule.kind.value,
                    flags=tuple(decision.flags), reason=_reason(code, rule, own),
                    name_checked=all(r.name_checked for _, r in items), shift_name=renamed,
                )
            )

    keys = [a.key for a in plan.assignments]
    if len(keys) != len(set(keys)):  # defensive: keys must be unique per plan
        raise AssertionError("Duplicate assignment keys in plan")
    plan.assignments.sort(key=lambda a: a.sort_key)
    return plan


def _reason(code: str, rule: DateRule, slots: list[SourceSlot]) -> str:
    where = ", ".join(f"{s.station} {s.period.value}" for s in slots)
    day = {"LAUNCH": "launch-day rules", "MANUAL_TIME_EDIT": "ordinary template, adjust times manually"}.get(
        rule.kind.value, "standard rules"
    )
    return f"{where} → {code} ({day})"
