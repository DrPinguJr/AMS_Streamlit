"""Run the real Selenium adapter against a local synthetic page shaped like QuickHR.

This proves the adapter's waits, hover/add, popup and reconciliation code paths
execute. It does NOT prove the live QuickHR selectors; see QuickHR/README.md.
Skipped automatically when Chrome cannot start.
"""

from __future__ import annotations

import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from QuickHR.roster_importer.journal import Journal
from QuickHR.roster_importer.runner import MODE_APPLY, MODE_VALIDATE, Progress, Runner, run_discovery
from tests.quickhr_helpers import COMPANY, plan_for
from tests.test_quickhr_runner import make_request

FIXTURES = Path(__file__).parent / "fixtures"
ROUTES = {
    "/": "quickhr_mock_login.html",
    "/view_profile.php": "quickhr_mock_login.html",
    "/timesheet-module/schedule/": "quickhr_mock_schedule.html",
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        name = ROUTES.get(self.path.split("?")[0])
        if name is None:
            self.send_response(404)
            self.end_headers()
            return
        body = (FIXTURES / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture(params=["rows shown", "?filtered", "?slow", "?scroll", "?yearend", "?lateweek"])
def site_factory(server, request):
    from QuickHR.roster_importer.browser import SeleniumQuickHRSite

    sites = []
    query = "" if request.param == "rows shown" else request.param

    def factory():
        site = SeleniumQuickHRSite(company_id=COMPANY, headless=True, wait_seconds=8,
                                   base_url=server + "/", schedule_url=server + "/timesheet-module/schedule/" + query)
        site.step_pause = 0.05
        site.rows_settle = 0.5
        site.empty_timeout = 2
        site.more_rows_wait = 1.5
        original_quit = site.quit

        def keep_state_then_quit():
            site.final_state = None
            if site.driver is not None:
                site.final_state = site.driver.execute_script(
                    "return window.state ? {assigns: state.assigns, cards: state.cards} : null")
            original_quit()

        site.quit = keep_state_then_quit
        sites.append(site)
        return site

    try:
        probe = factory()
        probe.start()
        probe.quit()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chrome unavailable: {type(exc).__name__}")
    sites.clear()
    factory.sites = sites
    factory.query = query
    return factory


def week_view(factory):
    """The same pages, but using Week View (Month View only as the fallback)."""
    def make():
        site = factory()
        site.month_view_first = False
        return site
    return make


def run(factory, items, mode=MODE_APPLY, journal=None):
    progress = Progress()
    request = make_request(items, mode=mode, allow_live=(mode == MODE_APPLY))
    Runner(factory, request, journal or Journal(COMPANY), progress, threading.Event(), queue.Queue(),
           assign_timeout=8).run()
    return progress


def test_validate_then_apply_floaters_and_normal_shift(site_factory) -> None:
    _, plan = plan_for({"E43": "Evan Fixture", "E44": "Evan Fixture", "F5": "Alice Example"})
    items = plan.ready  # Evan FAS + FPS on 19 Dec, Alice NAS on 20 Dec; picker starts on the 7 Dec week

    # "?filtered" lists nobody until the employee filter is set; the run sets it to this run's staff.

    progress = run(site_factory, items, mode=MODE_VALIDATE)
    assert progress.state == "DONE", progress.message
    assert [progress.results[i.key][0] for i in items] == ["READY"] * 3, progress.results
    assert site_factory.sites[-1].final_state["assigns"] == 0

    progress = run(site_factory, items)
    assert progress.state == "DONE", progress.message
    assert [progress.results[i.key][0] for i in items] == ["ASSIGNED_VERIFIED"] * 3, progress.results
    state = site_factory.sites[-1].final_state
    assert state["assigns"] == 3
    evan = state["cards"]["SYN_005|2026-12-19"]
    assert [c["shift"] for c in evan] == ["GBTB-FLOATER-AM", "GBTB-FLOATER-PM"]


def test_discovery_reads_the_picker(site_factory) -> None:
    progress = Progress()
    directory = run_discovery(site_factory, "operator@example.test", "x", COMPANY, progress, queue.Queue())
    assert progress.state == "DONE", progress.message
    expected = "QuickHR employee picker" if site_factory.query == "?filtered" else "QuickHR schedule page"
    assert directory.source.startswith(expected)
    assert {("SYN_005", "Evan Fixture"), ("SYN_001", "Alice Example"), ("SYN_002", "Bala Sample")} <= {
        (e.staff_id, e.name) for e in directory.employees}
    if site_factory.query == "?scroll":
        assert len(directory.employees) == 63  # every row, not just the first 20 shown


def test_employee_map_by_id_only_on_a_slow_page(site_factory) -> None:
    from QuickHR.roster_importer.identity import Alias, Directory

    if site_factory.query != "?slow":
        pytest.skip("covered by the slow-loading page")
    # The roster says "Ev"; the Employee Map gives only the ID. QuickHR shows "Evan Fixture" on that row.
    _, plan = plan_for({"F5": "Ev"}, aliases=[Alias("Ev", "SYN_005")], directory_obj=Directory())
    progress = run(site_factory, plan.ready)
    assert [progress.results[i.key][0] for i in plan.ready] == ["ASSIGNED_VERIFIED"], (progress.results, progress.log[-8:])


def test_a_whole_month_moves_week_by_week(site_factory) -> None:
    if site_factory.query != "":
        pytest.skip("one page variant is enough")
    # Week View only: 17, 24 and 31 Dec are three different weeks; the page starts on the week of 7 Dec.
    _, plan = plan_for({"C5": "Alice Example", "J5": "Alice Example", "Q5": "Alice Example"})
    progress = run(week_view(site_factory), plan.ready)
    assert [progress.results[i.key][0] for i in plan.ready] == ["ASSIGNED_VERIFIED"] * 3, progress.results
    cards = site_factory.sites[-1].final_state["cards"]
    assert {"SYN_001|2026-12-17", "SYN_001|2026-12-24", "SYN_001|2026-12-31"} <= set(cards)
    assert sum("pressing next week" in line for line in progress.log) == 3  # 7→14→21→28 Dec


def test_hidden_browser_sends_live_view_pictures(site_factory) -> None:
    if site_factory.query != "":
        pytest.skip("one page variant is enough")
    _, plan = plan_for({"F5": "Alice Example"})
    progress = run(site_factory, plan.ready, mode=MODE_VALIDATE)
    assert progress.state == "DONE", progress.message
    assert progress.frame and progress.frame[:2] == b"\xff\xd8"  # a small JPEG


@pytest.mark.parametrize("month_first", [True, False])
def test_rows_far_down_a_long_list_are_found_in_every_week(site_factory, month_first) -> None:
    if site_factory.query != "?scroll":
        pytest.skip("covered by the page that loads rows as you scroll")
    # Alice is row 62 of 63; the page shows 20 rows at first and starts over in each new week or month.
    _, plan = plan_for({"C5": "Alice Example", "J5": "Alice Example", "Q5": "Alice Example"})
    progress = run(site_factory if month_first else week_view(site_factory), plan.ready, mode=MODE_VALIDATE)
    assert [progress.results[i.key][0] for i in plan.ready] == ["READY"] * 3, (progress.results, progress.log[-10:])
    loads = sum("All 63 staff rows loaded" in line for line in progress.log)
    assert loads == (0 if month_first else 3)  # Month View filters to Alice; Week View loads each week once


def test_people_left_out_of_a_week_are_found_in_month_view(site_factory) -> None:
    if site_factory.query != "?yearend":
        pytest.skip("covered by the page whose last week of the year lists only January staff")
    # Week View first: 17 Dec is found there; the week of 28 Dec does not list Alice, so 31 Dec uses Month View.
    _, plan = plan_for({"C5": "Alice Example", "Q5": "Alice Example"})
    progress = run(week_view(site_factory), plan.ready, mode=MODE_VALIDATE)
    assert [progress.results[i.key][0] for i in plan.ready] == ["READY"] * 2, (progress.results, progress.log[-10:])
    assert site_factory.sites[-1].final_state["assigns"] == 0
    assert any("Week View leaves some people out" in line for line in progress.log)

    progress = run(site_factory, plan.ready)  # default: Month View from the start
    assert [progress.results[i.key][0] for i in plan.ready] == ["ASSIGNED_VERIFIED"] * 2, (progress.results, progress.log[-10:])
    assert sum("Switching QuickHR to Month View" in line for line in progress.log) == 1
    cards = site_factory.sites[-1].final_state["cards"]
    assert {"SYN_001|2026-12-17", "SYN_001|2026-12-31"} <= set(cards)


def test_month_view_can_be_turned_off(site_factory) -> None:
    if site_factory.query != "?yearend":
        pytest.skip("covered by the page whose last week of the year lists only January staff")
    _, plan = plan_for({"Q5": "Alice Example"})

    def week_only():
        site = site_factory()
        site.month_view_first = site.month_view_fallback = False
        return site

    progress = run(week_only, plan.ready, mode=MODE_VALIDATE)
    assert "is not on the QuickHR schedule for the week of 28 Dec 2026" in progress.results[plan.ready[0].key][1]


def test_a_week_drawn_over_month_view_is_switched_back(site_factory) -> None:
    if site_factory.query != "?lateweek":
        pytest.skip("covered by the page that draws a late week over Month View")
    _, plan = plan_for({"C5": "Alice Example", "Q5": "Alice Example"})
    progress = run(site_factory, plan.ready, mode=MODE_VALIDATE)
    assert [progress.results[i.key][0] for i in plan.ready] == ["READY"] * 2, (progress.results, progress.log[-10:])
    assert any("switching views again" in line for line in progress.log), progress.log[-15:]


def test_the_page_shows_only_this_runs_staff(site_factory) -> None:
    if site_factory.query != "?scroll":
        pytest.skip("covered by the long list that loads rows as you scroll")
    # 60 filler rows plus Alice: with the employee filter only Alice's row is loaded.
    _, plan = plan_for({"C5": "Alice Example", "Q5": "Alice Example"})
    progress = run(site_factory, plan.ready, mode=MODE_VALIDATE)
    assert [progress.results[i.key][0] for i in plan.ready] == ["READY"] * 2, (progress.results, progress.log[-10:])
    assert any("Showing only the 1 staff in this run" in line for line in progress.log)
    assert not any("All 63 staff rows loaded" in line for line in progress.log)
