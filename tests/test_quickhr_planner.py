"""Role and timing rules from the brief, end to end through parser -> identity -> planner."""

from __future__ import annotations

from datetime import date

from QuickHR.roster_importer.identity import Alias
from QuickHR.roster_importer.templates import TEMPLATES
from tests.quickhr_helpers import codes, plan_for

ALICE, BALA, DEWI, EVAN, LEAD = "SYN_001", "SYN_002", "SYN_004", "SYN_005", "SYN_009"


def test_normal_am_and_pm_at_different_stations_is_one_nfs() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F8": "Alice Example"})  # Totoro AM + Cat Bus PM, 20 Dec
    assert codes(plan, ALICE, "2026-12-20") == ["NFS"]
    (item,) = [a for a in plan.ready if a.staff_id == ALICE]
    assert item.source_cells == ("F5", "F8") and item.stations == ("Totoro 1", "Cat Bus 1")


def test_normal_am_plus_floater_1_pm_is_nfs_on_standard_date() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F40": "Alice Example"})
    assert codes(plan, ALICE, "2026-12-20") == ["NFS"]


def test_no_face_blessing_both_is_mfs_and_counter_both_is_nfs() -> None:
    _, plan = plan_for({"F9": "Dewi Placeholder", "F10": "Dewi Placeholder", "F11": "Alice Example", "F12": "Alice Example"})
    assert codes(plan, DEWI, "2026-12-20") == ["MFS"]
    assert codes(plan, ALICE, "2026-12-20") == ["NFS"]


def test_launch_day_same_examples_are_mss_and_nsfs() -> None:
    _, plan = plan_for({"E9": "Dewi Placeholder", "E10": "Dewi Placeholder", "E11": "Alice Example", "E12": "Alice Example"})
    assert codes(plan, DEWI, "2026-12-19") == ["MSS"]
    assert codes(plan, ALICE, "2026-12-19") == ["NSFS"]


def test_launch_day_normal_halves() -> None:
    _, plan = plan_for({"E5": "Alice Example", "E6": "Bala Sample"})
    (am,) = [a for a in plan.ready if a.staff_id == ALICE]
    (pm,) = [a for a in plan.ready if a.staff_id == BALA]
    assert (am.code, am.start, am.end) == ("NSAS", "09:00", "15:30")
    assert (pm.code, pm.start, pm.end) == ("NSPS", "14:30", "21:00")


def test_launch_rules_only_on_the_full_iso_date() -> None:
    _, plan = plan_for({"B5": "Alice Example"}, first=date(2027, 1, 19), days=1, sheet_name="Roster Jan 2027")
    # Another month's sheet: labels still classify, and 19 Jan is a standard day.
    assert codes(plan, ALICE, "2027-01-19") == ["NAS"]


def test_floater_3_both_halves_are_two_separate_assignments_with_a_gap() -> None:
    _, plan = plan_for({"E43": "Evan Fixture", "E44": "Evan Fixture"})
    items = [a for a in plan.ready if a.staff_id == EVAN]
    assert [a.code for a in items] == ["FAS", "FPS"]
    assert items[0].end == "14:00" and items[1].start == "16:00"
    assert items[0].key != items[1].key
    assert items[0].source_cells == ("E43",) and items[1].source_cells == ("E44",)


def test_team_lead_on_launch_day_is_tlfs_10_to_21() -> None:
    _, plan = plan_for({"E4": "Lead One"})
    (item,) = [a for a in plan.ready if a.staff_id == LEAD]
    assert (item.code, item.start, item.end) == ("TLFS", "10:00", "21:00")


def test_rehearsal_date_is_manual_only_including_team_lead() -> None:
    cells = {"B4": "Lead One", **{f"B{r}": "REHEARSAL" for r in range(5, 43)}, "B7": "Alice Example"}
    parsed, plan = plan_for(cells)
    assert not [a for a in plan.assignments if a.day.isoformat() == "2026-12-16"]
    manual = [r for r in plan.review if r.category == "MANUAL_ONLY"]
    assert {r.source_cells[0] for r in manual} == {"B4", "B7"}
    assert sum(1 for i in parsed.issues if "REHEARSAL" in i.reason) == 37


def test_17_and_18_december_use_ordinary_templates_plus_manual_queue() -> None:
    _, plan = plan_for({"C5": "Alice Example", "D6": "Bala Sample", "D17": "Dewi Placeholder", "C4": "Lead One"})
    assert codes(plan, ALICE, "2026-12-17") == ["NAS"]
    assert codes(plan, BALA, "2026-12-18") == ["NPS"]
    assert codes(plan, LEAD, "2026-12-17") == ["TLFS"]
    flagged = {(a.staff_id, a.day.isoformat()) for a in plan.manual_adjustments}
    assert flagged == {(ALICE, "2026-12-17"), (BALA, "2026-12-18"), (DEWI, "2026-12-18"), (LEAD, "2026-12-17")}
    (foh,) = [a for a in plan.ready if a.staff_id == DEWI]
    assert any(f.startswith("CONTRADICTION") for f in foh.flags)


def test_unknown_name_is_not_planned_and_reported() -> None:
    _, plan = plan_for({"F5": "Nobody Known"})
    assert not plan.ready
    assert [r.category for r in plan.review] == ["UNRESOLVED"]


def test_homonyms_block_until_aliased() -> None:
    from tests.quickhr_helpers import directory

    twins = directory()
    twins.employees.append(type(twins.employees[0])("SYN_099", "alice  EXAMPLE"))
    _, plan = plan_for({"F5": "Alice Example"}, directory_obj=twins)
    assert not plan.ready and plan.review[0].category == "AMBIGUOUS"
    _, plan = plan_for({"F5": "Alice Example"}, directory_obj=twins, aliases=[Alias("Alice Example", "SYN_001")])
    assert codes(plan, ALICE, "2026-12-20") == ["NAS"]


def test_mixed_role_is_blocked_not_collapsed() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F10": "Alice Example"})  # Normal AM + Mascot PM
    assert not plan.ready
    (blocked,) = plan.assignments
    assert blocked.status == "BLOCKED" and "MIXED_ROLE" in blocked.reason


def test_launch_normal_plus_short_floater_is_mixed_role() -> None:
    _, plan = plan_for({"E11": "Alice Example", "E44": "Alice Example"})
    assert not plan.ready and "MIXED_ROLE" in plan.assignments[0].reason


def test_duplicate_am_is_blocked() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F7": "Alice Example"})
    assert not plan.ready and "DUPLICATE_AM" in plan.assignments[0].reason


def test_team_lead_also_on_a_station_is_blocked() -> None:
    _, plan = plan_for({"F4": "Lead One", "F5": "Lead One"})
    assert not plan.ready and "MIXED_ROLE" in plan.assignments[0].reason


def test_launch_half_mascot_is_blocked() -> None:
    _, plan = plan_for({"E9": "Dewi Placeholder"})
    assert not plan.ready and "MASCOT_LAUNCH_HALF" in plan.assignments[0].reason


def test_two_am_cells_are_not_a_full_day() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F39": "Alice Example"})  # Totoro AM + Floater 1 AM
    assert not plan.ready and "DUPLICATE_AM" in plan.assignments[0].reason


def test_unresolved_name_on_same_date_blocks_half_shift() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F6": "Alise Exampel"})
    assert not plan.ready
    assert "UNRESOLVED_SAME_DATE" in plan.assignments[0].reason
    unresolved = [r for r in plan.review if r.category == "UNRESOLVED"]
    assert unresolved[0].suggestions == ("Alice Example",)  # suggestion only, never applied


def test_alias_is_resolved_before_grouping() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F6": "A. Example"}, aliases=[Alias("A. Example", "SYN_001")])
    assert codes(plan, ALICE, "2026-12-20") == ["NFS"]


def test_comma_name_is_one_person() -> None:
    _, plan = plan_for({"F12": "Tan Wei Test, Ariel"})
    assert codes(plan, "SYN_008", "2026-12-20") == ["NPS"]


def test_assignment_key_shape_and_registry_times() -> None:
    _, plan = plan_for({"F5": "Alice Example"})
    (item,) = plan.ready
    assert item.key == "sel_244537|SYN_001|2026-12-20|Pjt - Bokseng (gbtb)|GBTB(NAS)|10:00|16:00"
    assert item.label == "Pjt - Bokseng (gbtb) - GBTB-NORMAL-AM"
    assert TEMPLATES["NSAS"].end == "15:30"  # label says 3pm; registry time wins
