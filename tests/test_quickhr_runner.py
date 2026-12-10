"""Runner safety with a mocked QuickHR site: no blind resubmission, no writes without approval."""

from __future__ import annotations

import queue
import threading
from dataclasses import replace

import pytest

from QuickHR.roster_importer.approval import freeze
from QuickHR.roster_importer.cells import Card, PopupState, expected_heading
from QuickHR.roster_importer.journal import Journal
from QuickHR.roster_importer.runner import (
    MODE_APPLY, MODE_VALIDATE, AddUnavailable, ItemProblem, Progress, RunRejected, RunRequest, Runner, SafetyStop,
    company_lock, preview,
)
from QuickHR.roster_importer.templates import PROJECT
from tests.quickhr_helpers import COMPANY, plan_for

DIGEST = "d" * 64


class FakeSite:
    """In-memory QuickHR: cards per (staff_id, date) plus switches for failure modes."""

    def __init__(self, cards=None, *, assign="ok", company_ok=True, heading=None, duplicate_option=False,
                 notifications=False, anchor_add=True, times=None, error_text="Overlapping shift"):
        self.cards = {k: list(v) for k, v in (cards or {}).items()}
        self.assign_mode = assign
        self.company_ok = company_ok
        self.heading = heading
        self.duplicate_option = duplicate_option
        self.notifications = notifications
        self.anchor_add = anchor_add
        self.times = times
        self.error_text = error_text
        self.clicks = 0
        self.popup = None
        self.selected = None
        self.closed_without_saving = 0
        self.quit_called = False

    def start(self): pass
    def login(self, email, password, otp_provider): assert email and password
    def open_schedule(self): pass

    def verify_company(self):
        if not self.company_ok:
            raise SafetyStop("authenticated company could not be confirmed")

    def read_cards(self, staff_id, name, day):
        return list(self.cards.get((staff_id, day), []))

    def open_add(self, staff_id, name, day, anchor):
        if anchor is not None and not self.anchor_add:
            raise AddUnavailable("add control on the existing card did not appear")
        self.popup = (staff_id, name, day)

    def popup_open(self): return self.popup is not None

    def select_template(self, item):
        if self.duplicate_option:
            raise ItemProblem(f"2 dropdown options equal {item.label!r}")
        self.selected = item

    def popup_state(self):
        _, name, day = self.popup
        item = self.selected
        start, end = self.times or (item.start, item.end)
        return PopupState(heading=self.heading or expected_heading(name, day), selected_label=item.label,
                          in_time=start, out_time=end, break_value="60", supervisor="Lead",
                          notifications_checked=self.notifications, assign_available=True)

    def click_assign(self):
        self.clicks += 1
        staff_id, _, day = self.popup
        item = self.selected
        if self.assign_mode in ("ok", "timeout_but_saved"):
            self.cards.setdefault((staff_id, day), []).append(card_for(item))
        if self.assign_mode != "error":
            self.popup = None

    def wait_after_assign(self, timeout):
        if self.assign_mode in ("timeout", "timeout_but_saved"):
            return "TIMEOUT", ""
        if self.assign_mode == "error":
            return "ERROR", self.error_text
        return "CLOSED", ""

    def close_popup(self):
        self.closed_without_saving += 1
        self.popup = None

    def quit(self): self.quit_called = True


def card_for(item, start=None, end=None) -> Card:
    return Card(PROJECT, item.template_name, f"{start or item.start} - {end or item.end}")


def make_request(items, mode=MODE_APPLY, allow_live=True, approval_keys=None, digest=DIGEST, **kw):
    approval = freeze(DIGEST, COMPANY, approval_keys if approval_keys is not None else [i.key for i in items], [])
    cell_plan = {}
    for item in items:
        cell_plan.setdefault((item.staff_id, item.day), []).append(item)
    return RunRequest(mode=mode, items=list(items), company_id=COMPANY, email="operator@example.test", password="x",
                      allow_live=allow_live, approval=approval, approval_digest_now=digest, cell_plan=cell_plan, **kw)


def run(site, items, journal=None, stop=False, **kw):
    journal = journal or Journal(COMPANY)
    progress, event = Progress(), threading.Event()
    if stop:
        event.set()
    Runner(lambda: site, make_request(items, **kw), journal, progress, event, queue.Queue(), assign_timeout=0.1).run()
    return progress, journal


def statuses(progress, items):
    return [progress.results[i.key][0] for i in items]


@pytest.fixture
def one_item():
    _, plan = plan_for({"F5": "Alice Example"})
    return plan.ready


@pytest.fixture
def floaters():
    _, plan = plan_for({"E43": "Evan Fixture", "E44": "Evan Fixture"})
    return plan.ready  # FAS then FPS


def test_apply_on_empty_cell_assigns_once_and_verifies(one_item) -> None:
    site = FakeSite()
    progress, journal = run(site, one_item)
    assert statuses(progress, one_item) == ["ASSIGNED_VERIFIED"]
    assert site.clicks == 1 and site.quit_called
    assert journal.get(one_item[0].key).attempts == 1


def test_rerun_after_success_never_duplicates(one_item) -> None:
    site = FakeSite()
    _, journal = run(site, one_item)
    progress, _ = run(site, one_item, journal=journal)
    assert site.clicks == 1
    assert statuses(progress, one_item) == ["ASSIGNED_VERIFIED"]
    # Even with a fresh journal the existing card is detected.
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["SKIPPED_EXISTING"] and site.clicks == 1


def test_manually_edited_shift_is_never_overwritten(one_item) -> None:
    item = one_item[0]
    site = FakeSite({(item.staff_id, item.day): [card_for(item, "12:00", "17:30")]})
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["CONFLICT"] and site.clicks == 0


def test_unknown_existing_duty_is_a_conflict(one_item) -> None:
    item = one_item[0]
    site = FakeSite({(item.staff_id, item.day): [Card(PROJECT, "GBTB-MASCOT-PM", "15:00 - 21:00")]})
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["CONFLICT"] and site.clicks == 0


def test_placeholder_card_blocks_submission(one_item) -> None:
    item = one_item[0]
    site = FakeSite({(item.staff_id, item.day): [Card("", "", "-")]})
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["CONFLICT"] and site.clicks == 0


def test_second_floater_added_on_existing_card(floaters) -> None:
    fas, fps = floaters
    site = FakeSite({(fas.staff_id, fas.day): [card_for(fas)]})
    progress, _ = run(site, floaters)
    assert statuses(progress, floaters) == ["SKIPPED_EXISTING", "ASSIGNED_VERIFIED"]
    assert site.clicks == 1 and len(site.cards[(fas.staff_id, fas.day)]) == 2


def test_both_floaters_present_skip_both(floaters) -> None:
    fas, fps = floaters
    site = FakeSite({(fas.staff_id, fas.day): [card_for(fas), card_for(fps)]})
    progress, _ = run(site, floaters)
    assert statuses(progress, floaters) == ["SKIPPED_EXISTING", "SKIPPED_EXISTING"] and site.clicks == 0


def test_second_floater_without_add_control_needs_manual_add(floaters) -> None:
    fas, _ = floaters
    site = FakeSite({(fas.staff_id, fas.day): [card_for(fas)]}, anchor_add=False)
    progress, _ = run(site, floaters)
    assert statuses(progress, floaters) == ["SKIPPED_EXISTING", "NEEDS_MANUAL_ADD"] and site.clicks == 0


def test_interrupted_first_floater_write_stops_before_the_second(floaters) -> None:
    site = FakeSite(assign="timeout")
    progress, journal = run(site, floaters)
    assert statuses(progress, floaters) == ["UNKNOWN", "CANCELLED"]
    assert site.clicks == 1 and progress.state == "STOPPED"

    # Next run reconciles the first item before considering the second; nothing is blindly retried.
    site.assign_mode = "ok"
    progress, _ = run(site, floaters, journal=journal)
    assert statuses(progress, floaters) == ["FAILED", "ASSIGNED_VERIFIED"]
    assert "reconciled" in progress.results[floaters[0].key][1]
    assert site.clicks == 2  # only the second floater was written; the first was not retried in this run


def test_timeout_after_assign_is_reconciled_not_resubmitted(one_item) -> None:
    site = FakeSite(assign="timeout_but_saved")
    progress, journal = run(site, one_item)
    assert statuses(progress, one_item) == ["UNKNOWN"] and site.clicks == 1
    progress, _ = run(site, one_item, journal=journal)
    assert statuses(progress, one_item) == ["ASSIGNED_VERIFIED"] and site.clicks == 1


def test_quickhr_error_after_assign_is_failed_and_popup_closed(one_item) -> None:
    site = FakeSite(assign="error")
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["FAILED"] and site.clicks == 1 and site.popup is None


def test_wrong_tenant_stops_without_submission(one_item) -> None:
    site = FakeSite(company_ok=False)
    progress, _ = run(site, one_item)
    assert site.clicks == 0 and progress.state == "STOPPED"
    assert statuses(progress, one_item) == ["CANCELLED"]


def test_wrong_popup_heading_or_date_blocks_submission(one_item) -> None:
    site = FakeSite(heading="Someone Else Schedule for Sun, 20 Dec")
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["FAILED"] and site.clicks == 0 and site.closed_without_saving == 1


def test_ambiguous_option_blocks_submission(one_item) -> None:
    site = FakeSite(duplicate_option=True)
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["FAILED"] and site.clicks == 0
    assert "2 dropdown options" in progress.results[one_item[0].key][1]


def test_changed_template_hours_block_submission(one_item) -> None:
    site = FakeSite(times=("10:00", "17:00"))
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["FAILED"] and site.clicks == 0


def test_notifications_ticked_stops_for_review(one_item) -> None:
    site = FakeSite(notifications=True)
    progress, _ = run(site, one_item)
    assert statuses(progress, one_item) == ["FAILED"] and site.clicks == 0


def test_read_only_validation_never_clicks_assign(one_item) -> None:
    site = FakeSite()
    progress, _ = run(site, one_item, mode=MODE_VALIDATE, allow_live=False, approval_keys=[])
    assert statuses(progress, one_item) == ["READY"] and site.clicks == 0 and site.closed_without_saving == 1


def test_stop_request_between_items(floaters) -> None:
    site = FakeSite()
    progress, _ = run(site, floaters, stop=True)
    assert statuses(progress, floaters) == ["CANCELLED", "CANCELLED"] and site.clicks == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"allow_live": False},  # QUICKHR_ALLOW_LIVE false
        {"digest": "e" * 64},  # stale approval: inputs changed after freezing
        {"approval_keys": []},  # no approval
        {"approval_keys": ["something-else"]},  # selection differs from the frozen approval
    ],
)
def test_live_apply_rejected_without_valid_approval_or_flag(one_item, changes) -> None:
    with pytest.raises(RunRejected):
        Runner(lambda: FakeSite(), make_request(one_item, **changes), Journal(COMPANY), Progress(),
               threading.Event(), queue.Queue())


def test_missing_secrets_reject_browser_runs(one_item) -> None:
    request = replace(make_request(one_item), email="", password="")
    with pytest.raises(RunRejected):
        Runner(lambda: FakeSite(), request, Journal(COMPANY), Progress(), threading.Event(), queue.Queue())


def test_blocked_items_can_never_be_run() -> None:
    _, plan = plan_for({"F5": "Alice Example", "F7": "Alice Example"})
    with pytest.raises(RunRejected):
        Runner(lambda: FakeSite(), make_request(plan.assignments), Journal(COMPANY), Progress(),
               threading.Event(), queue.Queue())


def test_offline_preview_never_touches_quickhr(one_item) -> None:
    result = preview(one_item)
    assert result[one_item[0].key][0] == "PREVIEW"


def test_overlapping_runs_for_the_same_company_are_rejected(one_item) -> None:
    site = FakeSite()
    with company_lock(COMPANY):
        progress, _ = run(site, one_item)
    assert progress.state == "ERROR" and "already active" in progress.message
    assert site.clicks == 0


def test_checkpoint_round_trip_marks_in_flight_unknown(one_item) -> None:
    journal = Journal(COMPANY)
    journal.record_intent(one_item[0].key)
    restored = Journal.from_json(journal.to_json(), COMPANY)
    assert restored.get(one_item[0].key).status == "UNKNOWN"
    assert restored.needs_reconcile([one_item[0].key]) == [one_item[0].key]
    with pytest.raises(ValueError):
        Journal.from_json(journal.to_json(), "sel_other")


def test_id_only_mapping_checks_the_popup_against_the_name_quickhr_shows() -> None:
    from QuickHR.roster_importer.identity import Alias, Directory

    _, plan = plan_for({"F5": "Lancey"}, aliases=[Alias("Lancey", "SYN_777")], directory_obj=Directory())
    (item,) = plan.ready
    assert item.staff_id == "SYN_777" and not item.name_checked

    class IdOnlySite(FakeSite):
        def read_cards(self, staff_id, name, day):
            assert name == ""  # found by staff ID only
            return super().read_cards(staff_id, name, day)

        def known_name(self, staff_id):
            return "Lancey Real Name"

        def popup_state(self):
            state = super().popup_state()
            return replace(state, heading=f"Lancey Real Name Schedule for {item.day:%a, %d %b}")

    site = IdOnlySite()
    progress, _ = run(site, plan.ready)
    assert statuses(progress, plan.ready) == ["ASSIGNED_VERIFIED"] and site.clicks == 1

    class UnknownName(IdOnlySite):
        def known_name(self, staff_id):
            return ""

    site = UnknownName()
    progress, _ = run(site, plan.ready)
    assert statuses(progress, plan.ready) == ["FAILED"] and site.clicks == 0


def test_add_anyway_adds_next_to_existing_and_placeholder_shifts(one_item) -> None:
    item = one_item[0]
    existing = [Card("", "", "-"), card_for(item, "12:00", "17:30")]
    site = FakeSite({(item.staff_id, item.day): list(existing)})
    progress, journal = run(site, one_item, add_anyway=True)
    assert statuses(progress, one_item) == ["ASSIGNED_VERIFIED"] and site.clicks == 1
    assert site.cards[(item.staff_id, item.day)][:2] == existing  # nothing edited or removed
    assert len(site.cards[(item.staff_id, item.day)]) == 3
    # Pressing the button again in the same session does not add it a second time.
    progress, _ = run(site, one_item, journal=journal, add_anyway=True)
    assert site.clicks == 1


def test_running_the_same_file_again_later_skips_shifts_already_added(one_item) -> None:
    item = one_item[0]
    site = FakeSite({(item.staff_id, item.day): [Card("", "", "-")]})
    run(site, one_item, add_anyway=True)
    assert site.clicks == 1
    # A new session (fresh journal, e.g. the page was reloaded) reads the cell and sees the shift is there.
    progress, _ = run(site, one_item, add_anyway=True)
    assert statuses(progress, one_item) == ["SKIPPED_EXISTING"] and site.clicks == 1
    assert len(site.cards[(item.staff_id, item.day)]) == 2


def test_add_anyway_without_add_control_needs_manual_add(one_item) -> None:
    item = one_item[0]
    site = FakeSite({(item.staff_id, item.day): [Card("", "", "-")]}, anchor_add=False)
    progress, _ = run(site, one_item, add_anyway=True)
    assert statuses(progress, one_item) == ["NEEDS_MANUAL_ADD"] and site.clicks == 0


def test_closing_chrome_stops_the_run_instead_of_failing_every_shift(floaters) -> None:
    class NoSuchWindowException(Exception):
        pass

    class ClosedSite(FakeSite):
        def read_cards(self, staff_id, name, day):
            raise NoSuchWindowException("no such window: target window already closed")

    site = ClosedSite()
    progress, _ = run(site, floaters)
    assert progress.state == "STOPPED" and "Chrome window was closed" in progress.message
    assert statuses(progress, floaters) == ["CANCELLED"] * len(floaters) and site.clicks == 0


def test_a_run_that_ends_early_says_where_it_stopped(floaters) -> None:
    class ClosesAfterOne(FakeSite):
        calls = 0

        def read_cards(self, staff_id, name, day):
            ClosesAfterOne.calls += 1
            if ClosesAfterOne.calls > 1:
                raise type("NoSuchWindowException", (Exception,), {})("no such window: target window already closed")
            return super().read_cards(staff_id, name, day)

    progress, _ = run(ClosesAfterOne(), floaters, mode=MODE_VALIDATE, allow_live=False)
    second = floaters[1]
    assert statuses(progress, floaters) == ["READY", "CANCELLED"]
    assert progress.stopped_at == f"Evan Fixture ({second.staff_id}) · {second.day:%a %d %b}"
    assert any("Stopped at Evan Fixture" in line and "1 shift(s) from there on were not reached" in line
               for line in progress.log)


def test_a_finished_run_has_no_stopping_point(one_item) -> None:
    progress, _ = run(FakeSite(), one_item)
    assert progress.stopped_at == ""


def test_an_unexpected_error_names_the_stage_and_keeps_partial_results(floaters, capsys) -> None:
    class BrokenSite(FakeSite):
        calls = 0

        def read_cards(self, staff_id, name, day):
            BrokenSite.calls += 1
            if BrokenSite.calls > 1:
                raise RuntimeError("boom")
            return super().read_cards(staff_id, name, day)

    site = BrokenSite()
    progress, _ = run(site, floaters, mode=MODE_VALIDATE, allow_live=False)
    results = statuses(progress, floaters)
    assert results[0] == "READY"  # the shift checked before the error is kept
    assert all(r == "FAILED" for r in results[1:])
    assert "unexpected RuntimeError: boom" in progress.results[floaters[1].key][1]
    assert any(line.endswith(f"Summary: {len(floaters)} shift(s) - 1 checked (not saved), {len(floaters) - 1} failed")
               for line in progress.log), progress.log[-3:]
    assert "Traceback (most recent call last)" in capsys.readouterr().out  # full details in the Terminal only
    assert site.clicks == 0


def test_an_error_before_the_shifts_says_where_it_happened(one_item) -> None:
    class NoSchedule(FakeSite):
        def open_schedule(self):
            raise RuntimeError("page did not load")

    progress, _ = run(NoSchedule(), one_item)
    assert progress.state == "ERROR"
    assert progress.message.startswith("Unexpected error while opening the Schedule page: RuntimeError")
    assert statuses(progress, one_item) == ["CANCELLED"]
    assert any("Summary: 1 shift(s) - 1 not done" in line for line in progress.log)


def test_linger_message_says_why() -> None:
    from QuickHR.roster_importer.runner import Progress, _linger_reason

    progress = Progress()
    progress.set(state="RUNNING")
    progress.result("a", "READY")
    assert _linger_reason(progress) == ""
    progress.result("b", "FAILED", "not on the schedule")
    assert "finished, but 1 shift(s) could not be done" in _linger_reason(progress)
    progress.set(state="ERROR")
    assert "unexpected error" in _linger_reason(progress)
