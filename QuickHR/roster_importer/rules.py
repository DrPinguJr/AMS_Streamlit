"""Date exceptions and the authoritative role/period -> template rules.

FT here means a full-day *assignment*, never the employee's contract type.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from enum import Enum


class Role(str, Enum):
    TEAM_LEAD = "Team Lead"
    NORMAL = "Normal"
    MASCOT = "Mascot"
    FLOATER_SHORT = "Floater (short)"


class Period(str, Enum):
    AM = "AM"
    PM = "PM"
    FULL = "Full"


class DayKind(str, Enum):
    STANDARD = "STANDARD"
    REHEARSAL_MANUAL_ONLY = "REHEARSAL_MANUAL_ONLY"
    MANUAL_TIME_EDIT = "MANUAL_TIME_EDIT"
    LAUNCH = "LAUNCH"


@dataclass(frozen=True)
class DateRule:
    kind: DayKind = DayKind.STANDARD
    notes: tuple[str, ...] = ()
    foh_pm_only: bool = False  # FOH runs PM only, so a named FOH AM slot contradicts the day notes
    foh_not_required: bool = False  # any named FOH slot contradicts the day notes


STANDARD_RULE = DateRule()

# Keyed by full ISO date so a 19th in another month is never treated as launch day.
DEFAULT_DATE_RULES: dict[str, DateRule] = {
    "2026-12-16": DateRule(
        DayKind.REHEARSAL_MANUAL_ONLY,
        (
            "Rehearsal: all staff 15:30–21:00. Cells mostly say REHEARSAL, so there is no reliable attendance list.",
            "Manual only, including Team Lead. Confirm before enabling this date.",
        ),
    ),
    "2026-12-17": DateRule(
        DayKind.MANUAL_TIME_EDIT,
        ("FOH 16:00–21:00 only", "Stress test 17:00–20:30 (all staff)"),
        foh_pm_only=True,
    ),
    "2026-12-18": DateRule(
        DayKind.MANUAL_TIME_EDIT,
        ("AM 12:00–17:30", "PM 16:30–21:00", "Full 12:00–21:00", "FOH not required"),
        foh_not_required=True,
    ),
    "2026-12-19": DateRule(
        DayKind.LAUNCH,
        ("Public launch: AM 09:00–15:30, PM 14:30–21:00, full 09:00–21:00", "Floaters 10:00–14:00 and 16:00–20:00"),
    ),
}

PROVISIONAL_KINDS = {DayKind.MANUAL_TIME_EDIT, DayKind.LAUNCH}


def rule_for(day: date, rules: dict[str, DateRule]) -> DateRule:
    return rules.get(day.isoformat(), STANDARD_RULE)


def rules_to_json(rules: dict[str, DateRule]) -> str:
    return json.dumps(
        {iso: {**asdict(rule), "kind": rule.kind.value, "notes": list(rule.notes)} for iso, rule in sorted(rules.items())},
        indent=2,
        ensure_ascii=False,
    )


def rules_from_json(text: str) -> dict[str, DateRule]:
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("Date rules must be a JSON object keyed by ISO date")
    rules: dict[str, DateRule] = {}
    for iso, body in raw.items():
        date.fromisoformat(iso)  # full ISO date only
        if not isinstance(body, dict):
            raise ValueError(f"{iso}: rule must be an object")
        unknown = set(body) - {"kind", "notes", "foh_pm_only", "foh_not_required"}
        if unknown:
            raise ValueError(f"{iso}: unknown keys {sorted(unknown)}")
        for flag in ("foh_pm_only", "foh_not_required"):
            if flag in body and not isinstance(body[flag], bool):
                raise ValueError(f"{iso}: {flag} must be true or false")
        rules[iso] = DateRule(
            DayKind(body.get("kind", "STANDARD")),
            tuple(str(n) for n in body.get("notes", [])),
            body.get("foh_pm_only", False),
            body.get("foh_not_required", False),
        )
    return rules


@dataclass(frozen=True)
class Duty:
    role: Role
    period: Period
    station: str
    cell: str


@dataclass
class DayDecision:
    codes: list[str] = field(default_factory=list)  # one entry per separate QuickHR assignment
    blockers: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


_NORMAL = {"AM": ("NAS", "NSAS"), "PM": ("NPS", "NSPS"), "BOTH": ("NFS", "NSFS")}
_MASCOT = {"AM": "MAS", "PM": "MPS", "BOTH": "MFS"}


def decide_day(duties: list[Duty], rule: DateRule) -> DayDecision:
    """Map every duty one employee holds on one date to templates, or block with reasons."""
    decision = DayDecision()
    if not duties:
        return decision
    if rule.kind is DayKind.REHEARSAL_MANUAL_ONLY:
        decision.blockers.append("MANUAL_ONLY: rehearsal date, handled manually (no attendees are inferred)")
        return decision

    roles = {d.role for d in duties}
    if len(roles) > 1:
        listed = ", ".join(f"{d.role.value} {d.period.value} ({d.station}, {d.cell})" for d in duties)
        decision.blockers.append(f"MIXED_ROLE: distinct roles on one day need review: {listed}")
        return decision

    role = roles.pop()
    periods = [d.period for d in duties]
    for p in {*periods}:
        if periods.count(p) > 1:
            cells = ", ".join(d.cell for d in duties if d.period is p)
            decision.blockers.append(f"DUPLICATE_{p.name}: {periods.count(p)} {p.value} duties ({cells})")
    if decision.blockers:
        return decision

    if role is Role.TEAM_LEAD:
        if periods != [Period.FULL]:
            decision.blockers.append("TEAM_LEAD: unexpected team lead period")
        else:
            decision.codes.append("TLFS")  # always 10:00-21:00, including launch day
            if rule.kind is DayKind.MANUAL_TIME_EDIT:
                decision.flags.append("MANUAL_TIME_EDIT_REQUIRED")
        return decision

    if Period.FULL in periods:
        decision.blockers.append(f"UNEXPECTED_PERIOD: full-day {role.value} slot")
        return decision
    both = set(periods) == {Period.AM, Period.PM}
    which = "BOTH" if both else periods[0].name
    launch = rule.kind is DayKind.LAUNCH

    if role is Role.NORMAL:
        decision.codes.append(_NORMAL[which][1 if launch else 0])
    elif role is Role.MASCOT:
        if launch and both:
            decision.codes.append("MSS")
        elif launch:
            decision.blockers.append("MASCOT_LAUNCH_HALF: no confirmed launch-day half-shift mascot template")
        else:
            decision.codes.append(_MASCOT[which])
    elif role is Role.FLOATER_SHORT:
        if not launch:
            decision.blockers.append("FLOATER_SHORT_DATE: Floater 3–5 outside launch day needs review")
        else:
            # Both halves are two separate assignments with a gap, never merged.
            decision.codes.extend(code for code, p in (("FAS", Period.AM), ("FPS", Period.PM)) if p in periods)

    if rule.kind is DayKind.MANUAL_TIME_EDIT and decision.codes:
        decision.flags.append("MANUAL_TIME_EDIT_REQUIRED")
    for d in duties:
        if not d.station.casefold().startswith("foh"):
            continue
        if rule.foh_not_required:
            decision.flags.append(f"CONTRADICTION: {d.station} named at {d.cell} but day notes say FOH not required")
        elif rule.foh_pm_only and d.period is Period.AM:
            decision.flags.append(f"CONTRADICTION: {d.station} AM named at {d.cell} but day notes say FOH runs PM only")
    return decision
