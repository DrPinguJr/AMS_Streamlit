"""Job runner for read-only validation and live apply, plus offline preview.

Safety properties:

- Live writes need ALL of: mode APPLY, QUICKHR_ALLOW_LIVE is a real ``True``, a
  frozen approval whose digest still matches, the item key inside that approval,
  and credentials. A server flag alone never writes.
- Intent is journaled before Assign is clicked. Assign is clicked at most once per
  item per run. An uncertain outcome becomes UNKNOWN and stops the run; it is
  reconciled by reading QuickHR at the start of the next run, never blindly retried.
- One run per company at a time (process lock + file lock).
- Stop requests are honoured between assignments.
"""

from __future__ import annotations

import os
import queue
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

from .approval import Approval, now_sgt
from .cells import Card, PopupState, classify_cell, popup_problems, verify_after_add
from .journal import (
    ASSIGNED_VERIFIED, CANCELLED, CONFLICT, DONE, FAILED, NEEDS_MANUAL_ADD, PREVIEW, READY, SKIPPED_EXISTING,
    UNKNOWN, Journal,
)
from .planner import PlannedAssignment

try:  # macOS / Linux
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

MODE_VALIDATE = "VALIDATE"
MODE_APPLY = "APPLY"


class SafetyStop(Exception):
    """Stop the whole run (wrong tenant, lost session, wrong week, uncertain write)."""


class ItemProblem(Exception):
    """The current item cannot proceed; nothing was written."""


class AddUnavailable(ItemProblem):
    """The add control could not be found for this cell."""


class RunRejected(Exception):
    """The run must not start."""


class Site(Protocol):
    def start(self) -> None: ...
    def login(self, email: str, password: str, otp_provider: Callable[[float], str | None]) -> None: ...
    def open_schedule(self) -> None: ...
    def verify_company(self) -> None: ...
    def read_cards(self, staff_id: str, name: str, day: date) -> list[Card]: ...
    def open_add(self, staff_id: str, name: str, day: date, anchor: int | None) -> None: ...
    def popup_open(self) -> bool: ...
    def select_template(self, item: PlannedAssignment) -> None: ...
    def popup_state(self) -> PopupState: ...
    def click_assign(self) -> None: ...
    def wait_after_assign(self, timeout: float) -> tuple[str, str]: ...
    def close_popup(self) -> None: ...
    def quit(self) -> None: ...


# --- locking --------------------------------------------------------------------------------------

_PROCESS_LOCKS: dict[str, threading.Lock] = {}
_REGISTRY_LOCK = threading.Lock()
LOCK_DIR = Path(tempfile.gettempdir()) / "quickhr_locks"


@contextmanager
def company_lock(company_id: str):
    """Exclusive per-company lock for this host. Not distributed: run a single app replica."""
    with _REGISTRY_LOCK:
        lock = _PROCESS_LOCKS.setdefault(company_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise RunRejected("Another QuickHR run for this company is already active")
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    try:
        handle = open(LOCK_DIR / f"{company_id}.lock", "a+")
    except OSError as exc:
        lock.release()
        raise RunRejected("Another QuickHR run for this company is active in another process") from exc
    try:
        try:
            _lock_file(handle)
        except OSError as exc:
            raise RunRejected("Another QuickHR run for this company is active in another process") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        yield
    finally:
        try:
            _unlock_file(handle)
        except OSError:
            pass
        finally:
            handle.close()
            lock.release()


def _lock_file(handle) -> None:
    """Non-blocking exclusive lock on an open file (flock on macOS/Linux, msvcrt on Windows)."""
    if fcntl is not None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)


def _unlock_file(handle) -> None:
    if fcntl is not None:
        fcntl.flock(handle, fcntl.LOCK_UN)
    else:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


# --- progress -------------------------------------------------------------------------------------

@dataclass
class Progress:
    state: str = "IDLE"  # STARTING, AWAITING_OTP, RUNNING, DONE, STOPPED, ERROR
    mode: str = ""
    total: int = 0
    done: int = 0
    current: str = ""
    stopped_at: str = ""  # the first shift not reached when a run ends early, e.g. "Alice Tan (AMS_00001) · Thu 17 Dec"
    message: str = ""
    results: dict[str, tuple[str, str]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    observed_labels: dict[str, str] = field(default_factory=dict)  # template code -> rendered label seen
    frame: bytes | None = field(default=None, repr=False)  # latest live-view picture (memory only)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def note(self, text: str) -> None:
        try:  # visible in the Terminal / Command Prompt window
            print(f"[QuickHR {now_sgt()[11:19]}] {text}", flush=True)
        except (UnicodeEncodeError, OSError):  # e.g. a Windows console that cannot show emoji
            pass
        with self.lock:
            self.log.append(f"{now_sgt()}  {text}")
            del self.log[:-300]

    def set(self, **changes) -> None:
        with self.lock:
            for k, v in changes.items():
                setattr(self, k, v)

    def result(self, key: str, status: str, note: str = "") -> None:
        with self.lock:
            self.results[key] = (status, note)
            self.done = len(self.results)

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "state": self.state, "mode": self.mode, "total": self.total, "done": self.done,
                "current": self.current, "stopped_at": self.stopped_at, "message": self.message,
                "results": dict(self.results),
                "log": list(self.log), "observed_labels": dict(self.observed_labels), "frame": self.frame,
            }


def _site_name(item: PlannedAssignment) -> str:
    """Name used to find the QuickHR row: '' means match by staff ID only."""
    return item.matched_name if item.name_checked else ""


def preview(items: list[PlannedAssignment]) -> dict[str, tuple[str, str]]:
    """Offline preview: no browser, no credentials, zero writes."""
    return {item.key: (PREVIEW, f"would assign {item.label} {item.start}-{item.end}") for item in items}


# --- runner ---------------------------------------------------------------------------------------

@dataclass
class RunRequest:
    mode: str
    items: list[PlannedAssignment]
    company_id: str
    email: str = field(repr=False, default="")
    password: str = field(repr=False, default="")
    allow_live: bool = False
    approval: Approval | None = None
    approval_digest_now: str = ""  # digest of the inputs when Apply was pressed
    cell_plan: dict[tuple[str, date], list[PlannedAssignment]] = field(default_factory=dict)
    add_anyway: bool = False  # add even when the cell already has shifts (they are never edited or deleted)


def _browser_gone(exc: Exception) -> bool:
    """True when Chrome itself was closed or crashed: every later step would fail the same way."""
    text = str(exc).casefold()
    return type(exc).__name__ in ("NoSuchWindowException", "InvalidSessionIdException") or any(
        phrase in text for phrase in ("no such window", "invalid session id", "chrome not reachable"))


def check_request(request: RunRequest) -> None:
    """Raise RunRejected unless the request may start. Called again before every write."""
    if request.mode not in (MODE_VALIDATE, MODE_APPLY):
        raise RunRejected(f"Unknown mode {request.mode}")
    if not request.items:
        raise RunRejected("Nothing selected")
    if not request.email or not request.password:
        raise RunRejected("QuickHR credentials are not configured")
    if any(item.status != READY or not item.code for item in request.items):
        raise RunRejected("Only READY planned assignments can be run")
    if any(not item.staff_id or item.staff_id.startswith("?") for item in request.items):
        raise RunRejected("Every shift needs a real QuickHR staff ID (preview placeholders are never run)")
    if any(item.company_id != request.company_id for item in request.items):
        raise RunRejected("Selection belongs to a different company")
    if request.mode == MODE_APPLY:
        if request.allow_live is not True:
            raise RunRejected("Live writes are disabled (QUICKHR_ALLOW_LIVE is not true)")
        approval = request.approval
        if approval is None or approval.count == 0:
            raise RunRejected("No frozen approval")
        if approval.digest != request.approval_digest_now or approval.company_id != request.company_id:
            raise RunRejected("Approval is stale: inputs changed after it was frozen")
        if sorted(i.key for i in request.items) != list(approval.keys):
            raise RunRejected("Selection differs from the frozen approval")


class Runner:
    def __init__(
        self,
        site_factory: Callable[[], Site],
        request: RunRequest,
        journal: Journal,
        progress: Progress,
        stop_event: threading.Event,
        otp_queue: "queue.Queue[str]",
        assign_timeout: float = 30.0,
    ):
        check_request(request)
        self.site_factory = site_factory
        self.request = request
        self.journal = journal
        self.progress = progress
        self.stop_event = stop_event
        self.otp_queue = otp_queue
        self.assign_timeout = assign_timeout
        self._clicked: set[str] = set()  # keys whose Assign was clicked in this run
        self._stage = "starting"  # what the run was doing, for error messages

    # The OTP code is typed by the authorised operator; it is never stored.
    def _otp_provider(self, timeout: float) -> str | None:
        self.progress.set(state="AWAITING_OTP", message="Enter the verification code (or complete it in Chrome)")
        try:
            code = self.otp_queue.get(timeout=timeout)
        except queue.Empty:
            return None
        self.progress.set(state="STARTING", message="Verification code submitted")
        return code

    def run(self) -> None:
        req = self.request
        ordered = sorted(req.items, key=lambda a: a.sort_key)
        self.progress.set(state="STARTING", mode=req.mode, total=len(ordered), done=0, message="Starting browser")
        site: Site | None = None
        try:
            with company_lock(req.company_id):
                self._stage = "starting Chrome"
                site = self.site_factory()
                _attach(site, self.progress)
                site.start()
                self.progress.note("Browser started")
                self._stage = "logging in"
                site.login(req.email, req.password, self._otp_provider)
                self.progress.note("Logged in")
                self._stage = "opening the Schedule page"
                site.open_schedule()
                site.verify_company()
                self.progress.set(state="RUNNING", message="")
                if hasattr(site, "limit_to"):
                    site.limit_to({item.staff_id for item in ordered})  # the page then loads only these rows
                self._stage = "going through the shifts"
                self._run_items(site, ordered)
                self._stage = "finishing after the last shift"
        except RunRejected as exc:
            self.progress.set(state="ERROR", message=str(exc))
        except SafetyStop as exc:
            self.progress.set(state="STOPPED", message=f"Stopped safely while {self._stage}: {exc}")
        except Exception as exc:  # noqa: BLE001 - report the stage without leaking secrets
            self.progress.set(state="ERROR", message=f"Unexpected error while {self._stage}: "
                                                     f"{type(exc).__name__}: {_safe(str(exc))}")
            self.progress.note(f"Unexpected error while {self._stage}: {type(exc).__name__}: {_safe(str(exc))} "
                               f"({_where(exc)}; full details in the Terminal window)")
            _print_traceback(exc)
        finally:
            missing = [item for item in ordered if item.key not in self.progress.results]
            if missing:
                first = missing[0]
                self.progress.set(stopped_at=f"{first.matched_name} ({first.staff_id}) · {first.day:%a %d %b}")
                self.progress.note(f"Stopped at {first.matched_name} ({first.staff_id}), {first.day:%a %d %b}: "
                                   f"{len(missing)} shift(s) from there on were not reached")
            for item in ordered:
                if item.key not in self.progress.results:
                    note = "not attempted: run ended early"
                    self.progress.result(item.key, CANCELLED, note)
                    if not (self.journal.get(item.key) and self.journal.get(item.key).status in DONE):
                        self.journal.record(item.key, CANCELLED, note)
            self.progress.note(_summary(self.progress.results))
            if site is not None:
                _linger(site, self.progress, _linger_reason(self.progress))
                try:
                    site.quit()
                except Exception:  # noqa: BLE001
                    pass
            if self.progress.state in ("RUNNING", "STARTING"):
                self.progress.set(state="DONE", message="Finished")
            self.progress.set(current="")

    def _run_items(self, site: Site, ordered: list[PlannedAssignment]) -> None:
        # Reconcile uncertain items before anything else (e.g. an interrupted first floater write).
        for key in self.journal.needs_reconcile([i.key for i in ordered]):
            item = next(i for i in ordered if i.key == key)
            self._reconcile(site, item)

        people = list(dict.fromkeys(item.staff_id for item in ordered))
        for item in ordered:
            if item.key in self.progress.results:
                continue
            if self.stop_event.is_set():
                self.progress.set(message="Stopped by operator between assignments")
                self.progress.set(state="STOPPED")
                return
            entry = self.journal.get(item.key)
            if entry and entry.status in DONE:
                self.progress.result(item.key, entry.status, f"already recorded: {entry.note}")
                continue
            self.progress.set(current=f"{item.matched_name} ({item.staff_id}) · {item.day:%a %d %b} · {item.code} "
                                      f"(person {people.index(item.staff_id) + 1} of {len(people)})")
            try:
                status, note = self._process(site, item)
            except ItemProblem as exc:
                status, note = FAILED, str(exc)
                self._close_quietly(site)
            except SafetyStop as exc:
                status = UNKNOWN if item.key in self._clicked else FAILED
                self._finish(item, status, str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                _print_traceback(exc)
                if item.key in self._clicked:
                    self._finish(item, UNKNOWN, f"error after Assign: {type(exc).__name__}; reread before any retry")
                    raise SafetyStop("uncertain write; reconcile before continuing") from exc
                if _browser_gone(exc):
                    raise SafetyStop("the Chrome window was closed, so the run stopped") from exc
                status, note = FAILED, f"unexpected {type(exc).__name__}: {_safe(str(exc))} ({_where(exc)})"
                self._close_quietly(site)
            self._finish(item, status, note)
            if status == UNKNOWN:
                raise SafetyStop(f"uncertain result for {item.matched_name} {item.day}; reconcile before continuing")

    def _finish(self, item: PlannedAssignment, status: str, note: str) -> None:
        self.journal.record(item.key, status, note)
        self.progress.result(item.key, status, note)
        self.progress.note(f"{status}: {item.matched_name} {item.day.isoformat()} {item.code} {note}".strip())

    def _reconcile(self, site: Site, item: PlannedAssignment) -> None:
        cards = site.read_cards(item.staff_id, _site_name(item), item.day)
        exact = [c for c in cards if c.is_exactly(item)]
        if len(exact) == 1:
            self._finish(item, ASSIGNED_VERIFIED, "reconciled: card present after an uncertain write")
        elif not exact:
            self._finish(item, FAILED, "reconciled: card absent after an uncertain write; eligible for a new approved run")
        else:
            self._finish(item, CONFLICT, f"reconciled: {len(exact)} identical cards present")

    def _process(self, site: Site, item: PlannedAssignment) -> tuple[str, str]:
        siblings = [s for s in self.request.cell_plan.get((item.staff_id, item.day), []) if s.key != item.key]
        before = site.read_cards(item.staff_id, _site_name(item), item.day)
        decision = classify_cell(item, before, siblings, add_anyway=self.request.add_anyway)
        if decision.action == "SKIP_EXISTING":
            return SKIPPED_EXISTING, decision.reason
        if decision.action == "CONFLICT":
            return CONFLICT, decision.reason

        if site.popup_open():
            site.close_popup()
        try:
            site.open_add(item.staff_id, _site_name(item), item.day, decision.anchor)
        except AddUnavailable as exc:
            if before:
                return NEEDS_MANUAL_ADD, f"add control unavailable on the occupied cell: {exc}"
            raise
        site.select_template(item)
        state = site.popup_state()
        if state.selected_label:
            with self.progress.lock:
                self.progress.observed_labels[item.code] = state.selected_label
        problems = popup_problems(state, item, self._display_name(site, item))
        if problems:
            site.close_popup()
            return FAILED, "; ".join(problems)

        if self.request.mode == MODE_VALIDATE:
            site.close_popup()
            return READY, f"validated read-only ({state.in_time}-{state.out_time}, break {state.break_value or '—'}); popup closed without saving"

        # Live: revalidate everything immediately before the one click.
        check_request(self.request)
        if item.key not in self.request.approval.keys:
            site.close_popup()
            raise SafetyStop("item is not in the frozen approval")
        if self.stop_event.is_set():
            site.close_popup()
            return CANCELLED, "stop requested before Assign"
        site.verify_company()
        recheck = site.popup_state()
        problems = popup_problems(recheck, item, self._display_name(site, item))
        if problems or recheck != state:
            site.close_popup()
            return FAILED, "popup changed before Assign: " + "; ".join(problems or ["form values changed"])
        if item.key in self._clicked:
            raise SafetyStop("Assign already clicked for this item in this run")

        self.journal.record_intent(item.key)
        self._clicked.add(item.key)
        site.click_assign()
        outcome, detail = site.wait_after_assign(self.assign_timeout)
        if outcome == "TIMEOUT":
            return UNKNOWN, "no confirmation after Assign; reread QuickHR before any retry"
        if outcome == "ERROR":
            self._close_quietly(site)
            after = site.read_cards(item.staff_id, _site_name(item), item.day)
            if any(c.is_exactly(item) for c in after) and len(after) != len(before):
                return UNKNOWN, f"QuickHR showed an error but a card appeared: {detail}"
            return FAILED, f"QuickHR rejected the assignment: {_safe(detail)}"
        after = site.read_cards(item.staff_id, _site_name(item), item.day)
        problem = verify_after_add(before, after, item)
        if problem:
            return UNKNOWN, problem
        extra = f"; {len(before)} existing shift(s) left as they were" if before else ""
        return ASSIGNED_VERIFIED, f"saved and verified in the {item.day:%d %b} cell{extra}"

    @staticmethod
    def _display_name(site: Site, item: PlannedAssignment) -> str:
        if item.name_checked:
            return item.matched_name
        known = getattr(site, "known_name", None)
        return known(item.staff_id) if known else ""

    @staticmethod
    def _close_quietly(site: Site) -> None:
        try:
            if site.popup_open():
                site.close_popup()
        except Exception:  # noqa: BLE001
            pass


def _safe(text: str) -> str:
    """Trim driver messages; they can be long and must not carry page content verbatim."""
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return first[:200]


def run_discovery(site_factory: Callable[[], Site], email: str, password: str, company_id: str,
                  progress: Progress, otp_queue: "queue.Queue[str]"):
    """Read-only: log in and read the employee picker. Never opens an Add popup."""
    if not email or not password:
        progress.set(state="ERROR", message="QuickHR credentials are not configured")
        return None
    progress.set(state="STARTING", mode="DISCOVERY", total=0, done=0, message="Starting browser")
    site = None

    def otp(timeout: float) -> str | None:
        progress.set(state="AWAITING_OTP", message="Enter the verification code (or complete it in Chrome)")
        try:
            return otp_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    try:
        with company_lock(company_id):
            site = site_factory()
            _attach(site, progress)
            site.start()
            site.login(email, password, otp)
            site.open_schedule()
            site.verify_company()
            progress.set(state="RUNNING", message="Reading the employee picker")
            directory = site.discover_employees()
            progress.set(state="DONE", message=f"Found {len(directory.employees)} employees (read-only)")
            return directory
    except (RunRejected, SafetyStop) as exc:
        progress.set(state="ERROR", message=str(exc))
    except Exception as exc:  # noqa: BLE001
        progress.set(state="ERROR", message=f"{type(exc).__name__}: {_safe(str(exc))}")
    finally:
        if site is not None:
            _linger(site, progress, progress.state == "ERROR")
            try:
                site.quit()
            except Exception:  # noqa: BLE001
                pass
    return None


def _attach(site, progress: Progress) -> None:
    """Show each browser step (and, for hidden browsers, a live picture) on the page."""
    if hasattr(site, "log"):
        site.log = progress.note
    if getattr(site, "headless", False) and hasattr(site, "on_frame"):
        site.on_frame = lambda png: progress.set(frame=png)


def _linger(site, progress: Progress, reason: str) -> None:
    """After a problem, leave the visible Chrome window open briefly so the operator can see where it stopped."""
    seconds = getattr(site, "linger_seconds", 0)
    if reason and seconds:
        progress.note(f"{reason} - Chrome stays open {seconds} seconds so you can look")
        time.sleep(seconds)


def _linger_reason(progress: Progress) -> str:
    """Why the run needs a look: an error that ended it, or individual shifts that failed. '' if all is well."""
    if progress.state == "ERROR":
        return "The run stopped because of an unexpected error (see above)"
    if progress.state == "STOPPED":
        return "The run stopped before the end (see above)"
    bad = sum(status in (FAILED, UNKNOWN) for status, _ in progress.results.values())
    if bad:
        return (f"The run finished, but {bad} shift(s) could not be done - see the results table "
                "(filter on ❌ / ❓) or the report")
    return ""


_SUMMARY = ((READY, "checked (not saved)"), (ASSIGNED_VERIFIED, "added"), (SKIPPED_EXISTING, "already there"),
            (FAILED, "failed"), (CONFLICT, "something else already there"), (NEEDS_MANUAL_ADD, "add by hand"),
            (UNKNOWN, "check in QuickHR"), (CANCELLED, "not done"))


def _summary(results: dict[str, tuple[str, str]]) -> str:
    counts = {}
    for status, _ in results.values():
        counts[status] = counts.get(status, 0) + 1
    parts = [f"{counts.pop(status)} {label}" for status, label in _SUMMARY if status in counts]
    parts += [f"{n} {status}" for status, n in counts.items()]
    return f"Summary: {len(results)} shift(s) - " + (", ".join(parts) or "none")


def _where(exc: BaseException) -> str:
    """The innermost line of our own code that raised, e.g. 'browser.py:612 in _cell' (no values, no page text)."""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if "roster_importer" in f.filename]
    if not frames:
        return "outside the importer"
    last = frames[-1]
    return f"{os.path.basename(last.filename)}:{last.lineno} in {last.name}"


def _print_traceback(exc: BaseException) -> None:
    """Full traceback to the Terminal window only (never the page, report or screenshots)."""
    print("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), flush=True)
