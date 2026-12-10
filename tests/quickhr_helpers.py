"""Shared synthetic fixtures for the QuickHR roster importer tests (no real staff data)."""

from __future__ import annotations

from QuickHR.roster_importer.identity import Directory, Employee, Resolver
from QuickHR.roster_importer.parser import parse_workbook
from QuickHR.roster_importer.planner import build_plan
from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES
from QuickHR.roster_importer.synthetic import build_roster

COMPANY = "sel_244537"
PEOPLE = {
    "Alice Example": "SYN_001",
    "Bala Sample": "SYN_002",
    "Chen Mei Test": "SYN_003",
    "Dewi Placeholder": "SYN_004",
    "Evan Fixture": "SYN_005",
    "Tan Wei Test, Ariel": "SYN_008",
    "Lead One": "SYN_009",
}


def directory(extra: dict[str, str] | None = None) -> Directory:
    return Directory([Employee(i, n) for n, i in {**PEOPLE, **(extra or {})}.items()])


def plan_for(cells: dict, aliases=(), directory_obj: Directory | None = None, rules=None, shift_names=None,
             **build_kwargs):
    parsed = parse_workbook(build_roster(cells, **build_kwargs), build_kwargs.get("sheet_name", "Roster Dec 2026"))
    resolver = Resolver(directory_obj or directory(), list(aliases))
    return parsed, build_plan(parsed, resolver, rules or DEFAULT_DATE_RULES, {}, COMPANY, shift_names)


def codes(plan, staff_id: str, iso: str) -> list[str]:
    return [a.code for a in plan.ready if a.staff_id == staff_id and a.day.isoformat() == iso]
