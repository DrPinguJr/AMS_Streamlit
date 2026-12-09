"""Selenium adapter for the QuickHR Schedule page (Week View, with Month View as a fallback).

Locators live in ``selectors``. Every read is bounded; stale elements are
re-resolved; nothing falls back to arbitrary global buttons. The only writing
call is ``click_assign`` and only the runner decides when to make it.
"""

from __future__ import annotations

import base64
import os
import platform
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import date

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException, ElementNotInteractableException, NoSuchElementException,
    StaleElementReferenceException, TimeoutException, WebDriverException,
)
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select, WebDriverWait

from . import selectors as S
from .cells import Card, PopupState, map_month, map_week
from .identity import Directory, Employee, parse_picker_label
from .planner import PlannedAssignment
from .runner import AddUnavailable, ItemProblem, SafetyStop
from .templates import option_matches
from .text import clean, key

_IGNORED = (StaleElementReferenceException, NoSuchElementException)


def _browser_closed(exc: BaseException) -> bool:
    text = str(exc).casefold()
    return type(exc).__name__ in ("NoSuchWindowException", "InvalidSessionIdException") or any(
        p in text for p in ("no such window", "invalid session id", "chrome not reachable"))


class NotListed(ItemProblem):
    """The person has no row on the schedule currently shown."""
_CARD_ANCESTOR = "ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' details ')]"


def _text(element: WebElement) -> str:
    return clean(element.get_attribute("textContent") or element.text or "")


def chromium_paths() -> tuple[str | None, str | None]:
    """(browser binary, chromedriver) for server-side Chromium; (None, None) lets Selenium Manager decide."""
    binary = next((p for p in (shutil.which("chromium"), shutil.which("chromium-browser"),
                               "/usr/bin/chromium", "/usr/bin/chromium-browser") if p and os.path.exists(p)), None)
    driver = next((p for p in (shutil.which("chromedriver"), "/usr/bin/chromedriver",
                               "/usr/lib/chromium/chromedriver") if p and os.path.exists(p)), None)
    if platform.system() == "Darwin":
        return None, driver  # local Google Chrome via Selenium Manager
    return binary, driver


def has_display() -> bool:
    return platform.system() in ("Darwin", "Windows") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def environment_diagnostics() -> dict[str, str]:
    """Browser setup facts with no private data."""
    import selenium

    binary, driver = chromium_paths()
    return {
        "platform": f"{platform.system()} {platform.machine()}",
        "selenium": selenium.__version__,
        "browser binary": binary or "Selenium Manager / system Chrome",
        "chromedriver": driver or "Selenium Manager",
        "display available": "yes" if has_display() else "no (headless only)",
    }


class SeleniumQuickHRSite:
    def __init__(self, company_id: str = S.COMPANY_ID, headless: bool = False, wait_seconds: float = 45.0,
                 log: Callable[[str], None] | None = None, base_url: str = S.BASE_URL,
                 schedule_url: str = S.SCHEDULE_URL):
        if company_id == S.SANDBOX_COMPANY_ID:
            raise SafetyStop("The sandbox company must never be selected")
        if headless and base_url == S.BASE_URL and has_display():
            raise SafetyStop("On a computer with a screen, QuickHR runs always use a visible Chrome window")
        self.company_id = company_id
        self.headless = headless
        self.wait_seconds = wait_seconds
        self.log = log or (lambda _msg: None)
        self.base_url = base_url
        self.schedule_url = schedule_url
        self._names: dict[str, str] = {}  # staff ID -> name QuickHR shows on that row
        self._announced: set[str] = set()
        self._all_rows: tuple[str, int] = ("", 0)  # (week, row count) when every row was last loaded
        # QuickHR's Week View leaves people out in some weeks (e.g. 28 Dec 2026 - 3 Jan 2027 lists only staff
        # still employed in January). Month View lists everyone and loads the rows once per month instead of
        # once per week, so shifts are done in Month View from the start. With month_view_first off, Week View
        # is used and Month View only when someone is missing from a week (month_view_fallback).
        self.month_view_first = True
        self.month_view_fallback = True
        self.in_month_view = False
        # Staff IDs in this run. The page's employee filter is set to just them, so QuickHR loads far fewer
        # rows (a month of every staff row needs about 1.7 GB in Chrome, too much for the website's server).
        self.only_staff: tuple[str, ...] = ()
        self._filtered = 0  # how many staff the page's filter shows
        self.more_rows_wait = 8.0  # seconds to wait for QuickHR to add more rows after reaching the bottom
        self.rows_settle = 4.0  # rows must stop changing for this long before the list counts as loaded
        self.empty_timeout = 90.0  # give up waiting if the schedule shows no rows at all for this long
        self.step_pause = 0.35  # seconds between steps, so React settles and you can follow along
        self.linger_seconds = 0 if headless else 20  # keep a visible window open briefly after a failure
        self.driver: webdriver.Chrome | None = None
        self._profile: str | None = None
        # Live view for server runs: receives a PNG of the hidden browser every couple of seconds.
        self.on_frame: Callable[[bytes], None] | None = None
        self.frame_interval = 4.0  # the website's server has little CPU; pictures compete with the run itself
        self._last_frame = 0.0

    # --- lifecycle ---------------------------------------------------------------------------------
    def start(self) -> None:
        options = webdriver.ChromeOptions()
        self._profile = tempfile.mkdtemp(prefix="quickhr-chrome-")
        options.add_argument(f"--user-data-dir={self._profile}")
        options.add_argument("--window-size=1440,1000")
        options.add_argument("--disable-dev-shm-usage")
        options.add_experimental_option("prefs", {"credentials_enable_service": False,
                                                  "profile.password_manager_enabled": False})
        if self.headless:
            options.add_argument("--headless=new")
            options.add_argument("--disable-gpu")
        binary, driver_path = chromium_paths()
        if binary:
            options.binary_location = binary
        try:
            self.driver = webdriver.Chrome(options=options, service=self._service(driver_path))
        except WebDriverException as exc:
            if not (self.headless and platform.system() == "Linux" and not has_display()):
                raise
            # Streamlit Community Cloud containers usually cannot start Chromium's sandbox. The browser
            # only ever visits QuickHR in a throwaway container, so retry without it there (and only there).
            self.log(f"Chromium could not start with its sandbox ({type(exc).__name__}); retrying without it")
            options.add_argument("--no-sandbox")
            self.driver = webdriver.Chrome(options=options, service=self._service(driver_path))
        self.driver.set_page_load_timeout(90)
        self.log(f"Browser started ({'hidden, live view on the page' if self.headless else 'visible window'})")

    @staticmethod
    def _service(driver_path: str | None) -> Service:
        return Service(executable_path=driver_path) if driver_path else Service()

    def _snap(self, force: bool = False) -> None:
        """Send a picture of the hidden browser to the page (throttled). Never stored anywhere."""
        if self.on_frame is None or self.driver is None:
            return
        now = time.monotonic()
        if not force and now - self._last_frame < self.frame_interval:
            return
        self._last_frame = now
        try:
            self.on_frame(self._small_picture())
        except Exception:  # noqa: BLE001 - a missed frame never matters
            pass

    def _small_picture(self) -> bytes:
        """A small JPEG of the page: much cheaper to make and send than a full-size PNG."""
        try:
            shot = self.driver.execute_cdp_cmd("Page.captureScreenshot", {"format": "jpeg", "quality": 40})
            return base64.b64decode(shot["data"])
        except Exception:  # noqa: BLE001 - older Chromium: fall back to the standard screenshot
            return self.driver.get_screenshot_as_png()

    def quit(self) -> None:
        self._snap(force=True)
        try:
            if self.driver is not None:
                self.driver.quit()
        finally:
            self.driver = None
            if self._profile:
                shutil.rmtree(self._profile, ignore_errors=True)
                self._profile = None

    def browser_versions(self) -> dict[str, str]:
        caps = self.driver.capabilities if self.driver else {}
        return {"browser": str(caps.get("browserVersion", "?")),
                "chromedriver": str(caps.get("chrome", {}).get("chromedriverVersion", "?")).split(" ")[0]}

    # --- small helpers -------------------------------------------------------------------------------
    @property
    def d(self) -> webdriver.Chrome:
        if self.driver is None:
            raise SafetyStop("browser is not running")
        return self.driver

    @staticmethod
    def _visible(root, selector: str, by: str = By.CSS_SELECTOR) -> list[WebElement]:
        out = []
        for element in root.find_elements(by, selector):
            try:
                if element.is_displayed():
                    out.append(element)
            except StaleElementReferenceException:
                continue
        return out

    def _one(self, root, selector: str, by: str = By.CSS_SELECTOR, what: str = "") -> WebElement | None:
        items = self._visible(root, selector, by)
        if len(items) > 1:
            raise ItemProblem(f"ambiguous locator for {what or selector}: {len(items)} matches")
        return items[0] if items else None

    def _wait(self, condition: Callable[[], object], timeout: float | None = None, what: str = "") -> object:
        def check(_driver):
            self._snap()
            return condition()
        try:
            return WebDriverWait(self.d, timeout or self.wait_seconds, poll_frequency=0.25,
                                 ignored_exceptions=_IGNORED).until(check)
        except TimeoutException as exc:
            raise ItemProblem(f"timed out waiting for {what}") from exc

    def _exact_text(self, root, selector: str, text: str) -> WebElement | None:
        items = [e for e in self._visible(root, selector) if key(e.text) == key(text)]
        if len(items) > 1:
            raise ItemProblem(f"{len(items)} '{text}' elements")
        return items[0] if items else None

    @staticmethod
    def _fill(element: WebElement, value: str) -> None:
        element.clear()
        element.send_keys(value)

    # --- login -------------------------------------------------------------------------------------
    def _login_state(self) -> str:
        if self._visible(self.d, f"a#{self.company_id}.submitC"):
            return "COMPANY"
        if self._visible(self.d, S.css("otp_input")):
            return "OTP"
        if S.PROFILE_PATH in self.d.current_url and not self._visible(self.d, S.css("login_password")):
            return "PROFILE"
        if any(e.text.strip() for e in self._visible(self.d, S.css("login_error"))):
            return "ERROR"
        return ""

    def login(self, email: str, password: str, otp_provider: Callable[[float], str | None]) -> None:
        self.d.get(self.base_url)
        if not self._visible(self.d, S.css("login_email")):
            link = self._wait(lambda: self._one(self.d, S.css("password_login_link")), what="password login link")
            link.click()
        self._fill(self._wait(lambda: self._one(self.d, S.css("login_email")), what="email field"), email)
        self._fill(self._wait(lambda: self._one(self.d, S.css("login_password")), what="password field"), password)
        self._wait(lambda: self._one(self.d, S.css("login_submit")), what="login button").click()  # once
        self.log("Login submitted")

        deadline = time.monotonic() + 300
        otp_sent = False
        while True:
            if time.monotonic() > deadline:
                raise SafetyStop("login did not reach a known state within 5 minutes")
            state = self._login_state()
            if state in ("COMPANY", "PROFILE"):
                break
            if state == "ERROR":
                raise SafetyStop("QuickHR rejected the login; check the credentials in secrets")
            if state == "OTP" and not otp_sent:
                code = otp_provider(5.0)
                if code:
                    field = self._one(self.d, S.css("otp_input"))
                    if field is not None:
                        self._fill(field, code.strip())
                        self._wait(lambda: self._one(self.d, S.css("otp_submit")), what="OTP submit").click()
                        otp_sent = True
                        self.log("Verification code submitted")
                continue
            time.sleep(1)
            self._snap()

        link = self._one(self.d, f"a#{self.company_id}.submitC")
        if link is not None:
            if key(link.text) != key(S.COMPANY_NAME):
                raise SafetyStop("company link text does not match the expected company")
            link.click()
            self._wait(lambda: S.PROFILE_PATH in self.d.current_url, what="company selection")
        self.log("Company selected")

    # --- schedule page -----------------------------------------------------------------------------
    def open_schedule(self) -> None:
        self.d.get(self.schedule_url)
        self.verify_company()
        self._wait(lambda: self.d.find_elements(By.XPATH, f"//*[normalize-space(text())='{S.SCHEDULE_TEMPLATE_TEXT}']"),
                   what="Schedule Template marker")
        view = Select(self._wait(lambda: self._one(self.d, S.css("view_select")), what="view selector"))
        if clean(view.first_selected_option.text) != S.WEEK_VIEW:
            view.select_by_visible_text(S.WEEK_VIEW)
        self._wait(self._week_map, timeout=180, what="seven week headings")
        self.wait_for_rows_loaded()
        self.in_month_view = False
        # Switch only after the first week has finished loading: switching earlier lets that slow week load
        # finish afterwards and draw a week over Month View (seen on QuickHR, 9 Dec 2026).
        if self.month_view_first:
            self.use_month_view()

    def verify_company(self) -> None:
        if not self.d.current_url.startswith(self.schedule_url):
            raise SafetyStop("not on the Schedule page")
        try:
            ok = self._wait(lambda: self._exact_text(self.d, "a", S.COMPANY_NAME), timeout=10, what="company name")
        except ItemProblem as exc:
            raise SafetyStop("authenticated company could not be confirmed") from exc
        if not ok:
            raise SafetyStop("authenticated company could not be confirmed")

    def popup_open(self) -> bool:
        return bool(self._visible(self.d, S.css("popup")))

    def _popup(self) -> WebElement:
        popup = self._one(self.d, S.css("popup"), what="popup")
        if popup is None:
            raise ItemProblem("popup is not open")
        return popup

    # --- week navigation ---------------------------------------------------------------------------
    _HEADER_JS = """
        var low = arguments[0], high = arguments[1];
        var rows = Array.prototype.filter.call(document.querySelectorAll('tr'), function (r) {
          if (!r.getClientRects().length || getComputedStyle(r).visibility === 'hidden') return false;
          var n = 0;
          for (var i = 0; i < r.children.length; i++) {
            var c = r.children[i];
            if (c.tagName === 'TH' && c.getClientRects().length) n++;
          }
          return n >= low && n <= high;
        });
        return rows.length === 1 ? rows[0] : null;"""

    def _header_row(self, low: int = 8, high: int = 8) -> WebElement | None:
        return self.d.execute_script(self._HEADER_JS, low, high)

    def _week_map(self) -> dict[date, int] | bool:
        row = self._header_row()
        picker = self._one(self.d, S.css("date_picker"))
        if row is None or picker is None:
            return False
        try:
            return map_week(picker.get_attribute("value") or "", [_text(th) for th in self._visible(row, "th")[1:]])
        except ValueError:
            return False

    def show_week(self, day: date) -> dict[date, int]:
        for _ in range(60):
            mapping = self._wait(self._week_map, what="week headings")
            if day in mapping:
                return mapping
            old = self._one(self.d, S.css("date_picker")).get_attribute("value")
            forward = day > max(mapping)
            control = S.css("week_next") if forward else S.css("week_prev")
            self.log(f"{day:%d %b} is not on this week ({old}); pressing {'next' if forward else 'previous'} week")
            self._wait(lambda: self._one(self.d, control), what="week arrow").click()
            try:
                self._wait(lambda: self._one(self.d, S.css("date_picker")).get_attribute("value") != old,
                           timeout=60, what="week change")
            except ItemProblem as exc:
                raise SafetyStop("week navigation made no progress") from exc
            self._wait(self._week_map, timeout=120, what="new week headings")
            self.wait_for_rows_loaded()  # the new week loads slowly; let it finish before touching cells
        raise SafetyStop("week navigation limit reached")

    # --- month view (fallback) ---------------------------------------------------------------------
    def _month_map(self) -> dict[date, int] | bool:
        row = self._header_row(29, 32)  # name column + one column per day
        if row is None:
            return False
        headings = self.d.execute_script("""
            return Array.prototype.filter.call(arguments[0].children, function (c) {
              return c.tagName === 'TH' && c.getClientRects().length;
            }).map(function (c) { return (c.innerText || c.textContent || '').replace(/\\s+/g, ' '); });""", row)
        try:
            return map_month(self._picker_value(), [clean(h) for h in headings[1:]])
        except ValueError:
            return False

    def _wait_month_map(self, timeout: float, what: str = "month day headings") -> dict[date, int]:
        """Wait for the month's day headings. QuickHR sometimes draws them only after the page is scrolled."""
        deadline = time.monotonic() + timeout
        nudged = time.monotonic()
        while True:
            try:
                mapping = self._month_map()
            except _IGNORED:
                mapping = False
            if mapping:
                return mapping
            if time.monotonic() > deadline:
                raise ItemProblem(f"timed out waiting for {what}")
            if time.monotonic() - nudged > 3:
                self.d.execute_script(self._SCROLL_JS, "nudge")
                self.d.execute_script(self._SCROLL_JS, "bottom")
                self.d.execute_script(self._SCROLL_JS, "top")
                nudged = time.monotonic()
            time.sleep(0.25)
            self._snap()

    def _view_select(self) -> Select:
        return Select(self._wait(lambda: self._one(self.d, S.css("view_select")), what="view selector"))

    def use_month_view(self) -> None:
        """Switch the page to Month View (again after a reload, which puts QuickHR back on Week View).

        QuickHR sometimes finishes a slow week load after the switch and draws a week while the selector
        still says Month View. Choosing Month View again then does nothing, so go to Week View and back.
        """
        for attempt in range(3):
            view = self._view_select()
            if clean(view.first_selected_option.text) == S.MONTH_VIEW:
                try:
                    self._wait_month_map(timeout=15)
                    self.in_month_view = True
                    return
                except ItemProblem:
                    pass
                self.log("QuickHR is showing a week although Month View is selected; switching views again")
                view.select_by_visible_text(S.WEEK_VIEW)
                self._wait(self._week_map, timeout=180, what="seven week headings")
                self.wait_for_rows_loaded()
                view = self._view_select()
            self.log("Switching QuickHR to Month View")
            view.select_by_visible_text(S.MONTH_VIEW)
            try:
                self._wait_month_map(timeout=90)
            except ItemProblem:
                continue
            self.wait_for_rows_loaded()
            if self._month_map():  # still Month View once the rows have loaded
                self.in_month_view = True
                return
        raise ItemProblem("QuickHR would not stay in Month View")

    def show_month(self, day: date) -> dict[date, int]:
        for _ in range(24):
            mapping = self._wait_month_map(timeout=self.wait_seconds, what="month headings")
            if day in mapping:
                return mapping
            old = self._picker_value()
            forward = day > max(mapping)
            control = S.css("week_next") if forward else S.css("week_prev")
            self.log(f"{day:%d %b %Y} is not in {old}; pressing {'next' if forward else 'previous'} month")
            self._wait(lambda: self._one(self.d, control), what="month arrow").click()
            try:
                self._wait(lambda: self._picker_value() != old, timeout=60, what="month change")
            except ItemProblem as exc:
                raise SafetyStop("month navigation made no progress") from exc
            self._wait_month_map(timeout=120, what="new month headings")
            self.wait_for_rows_loaded()
        raise SafetyStop("month navigation limit reached")

    # --- employee filter ---------------------------------------------------------------------------
    def limit_to(self, staff_ids) -> None:
        """Only the staff in this run need rows; the filter is set before the first shift (and after a reload)."""
        self.only_staff = tuple(sorted(set(staff_ids)))

    def _filter_label(self) -> str:
        return clean(self.d.execute_script(
            "var e = document.querySelector(arguments[0]); return e ? e.innerText : '';", S.css("employee_picker")) or "")

    def _ensure_staff_filter(self) -> None:
        """Tick this run's staff in the page's employee filter and press Go (a view filter; nothing is saved).

        If the filter cannot be set, the run carries on with every staff row (slower, never wrong).
        """
        if not self.only_staff or self._filter_label() == f"{self._filtered} selected":
            return
        try:
            self._apply_staff_filter()
        except (ItemProblem, WebDriverException) as exc:
            if _browser_closed(exc):
                raise
            self.log(f"Could not set the employee filter ({type(exc).__name__}); showing everyone instead")
            self.only_staff = ()
            try:
                self._close_picker()
            except (ItemProblem, WebDriverException):
                pass

    def _click_filter(self, element: WebElement) -> None:
        """Click a control of the employee filter (a view filter; never a schedule change)."""
        try:
            element.click()
        except (ElementClickInterceptedException, ElementNotInteractableException):
            self.d.execute_script("arguments[0].click();", element)

    def _apply_staff_filter(self) -> None:
        self.d.execute_script(self._SCROLL_JS, "top")
        self.log(f"Showing only the {len(self.only_staff)} staff in this run (employee filter)")
        self._open_picker()
        scope = self._picker_scope()
        boxes = scope.find_elements(By.CSS_SELECTOR, "input[type=checkbox]")
        labels = self.d.execute_script("""return arguments[0].map(function (b) {
            var l = b.closest('label') || b.parentElement; return (l && l.innerText || '').trim(); });""", boxes)
        wanted = {f"({i})".casefold() for i in self.only_staff}
        ticked = 0
        for box, label in zip(boxes, labels):
            mine = any(clean(label).casefold().endswith(w) for w in wanted)
            if mine != box.is_selected() and clean(label).casefold() != "select all":
                self.d.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", box)
                self._click_filter(box if box.is_displayed() else box.find_element(By.XPATH, "ancestor::label[1]"))
            ticked += mine
        checked = self.d.execute_script("""return arguments[0].filter(function (b) { return b.checked; }).length;""",
                                        [b for b, label in zip(boxes, labels) if clean(label).casefold() != "select all"])
        if checked != ticked:
            raise ItemProblem(f"the employee filter shows {checked} ticked instead of {ticked}")
        if ticked == 0:
            self._close_picker()
            self.log("None of this run's staff are in the employee filter list; showing everyone instead")
            self.only_staff = ()
            return
        missing = len(self.only_staff) - ticked
        if missing:
            self.log(f"{missing} staff ID(s) in this run are not in QuickHR's employee list")
        self._filtered = ticked
        self._close_picker()
        for attempt in range(2):
            self._click_filter(self._wait(lambda: self._one(self.d, S.css("search_go")), what="Go button"))
            self._pause()
            self._all_rows = ("", 0)
            self.wait_for_rows_loaded()
            if self.load_all_rows() <= ticked:
                return
            if attempt == 0:  # rows from a load that was still running came in unfiltered: apply it again
                self.log("Some other staff rows came back in; pressing Go on the filter again")
        self.log("The employee filter did not fully apply; carrying on with the rows shown")

    # --- employee row ------------------------------------------------------------------------------
    # Strategy: find the person's row straight away on the page (scrolling to load more rows);
    # only if that fails, use the employee picker search as a fallback.

    @staticmethod
    def _identity_lines(first_cell: WebElement) -> list[str]:
        return [clean(line) for line in (first_cell.text or "").splitlines() if clean(line)]

    @staticmethod
    def _has_id(lines: list[str], staff_id: str) -> bool:
        token = re.compile(rf"(?<![\w]){re.escape(staff_id)}(?![\w])")
        return any(token.search(line) for line in lines)

    # One JavaScript call reads every row at once: fast with hundreds of staff rows, and never stale.
    _ROWS_JS = """
        var countOnly = arguments[0], out = [];
        document.querySelectorAll('tr').forEach(function (tr) {
          var cells = [], hasTd = false;
          for (var i = 0; i < tr.children.length; i++) {
            var tag = tr.children[i].tagName;
            if (tag === 'TD' || tag === 'TH') cells.push(tr.children[i]);
            if (tag === 'TD') hasTd = true;
          }
          if (cells.length < 8 || !hasTd) return;
          if (countOnly) { out.push(0); return; }
          var first = cells[0];
          var texts = function (sel) {
            return Array.prototype.map.call(first.querySelectorAll(sel), function (e) { return e.innerText || ''; });
          };
          out.push([tr, first.innerText || '', texts('h4'), texts('p')]);
        });
        return countOnly ? out.length : out;"""

    def _row_snapshot(self) -> list[tuple[WebElement, list[str], list[str], list[str]]]:
        """(row, identity lines, h4 texts, p texts) for every table row that has day cells."""
        out = []
        for tr, text, heads, paras in self.d.execute_script(self._ROWS_JS, False) or []:
            out.append((tr, [clean(line) for line in text.splitlines() if clean(line)],
                        [clean(h) for h in heads if clean(h)], [clean(p) for p in paras if clean(p)]))
        return out

    def _row_count(self) -> int:
        return int(self.d.execute_script(self._ROWS_JS, True) or 0)

    @staticmethod
    def _row_name(heads: list[str], lines: list[str], staff_id: str) -> str:
        """The name QuickHR shows in a row's first cell."""
        if len(heads) == 1:
            return heads[0]
        others = [line for line in lines if staff_id not in line]
        return others[0] if others else ""

    def known_name(self, staff_id: str) -> str:
        return self._names.get(staff_id, "")

    def _rows_for(self, staff_id: str, name: str) -> list[WebElement]:
        """Rows whose first cell shows this staff ID. ``name`` '' means match by ID only."""
        matches = []
        for tr, lines, heads, _ in self._row_snapshot():
            if not self._has_id(lines, staff_id):
                continue
            shown = self._row_name(heads, lines, staff_id)
            if name and key(shown) != key(name) and not any(key(line) == key(name) for line in lines):
                raise ItemProblem(f"the row with ID {staff_id} shows a different name ({shown})")
            if shown:
                self._names.setdefault(staff_id, shown)
            matches.append(tr)
        if len(matches) > 1:
            raise ItemProblem(f"{len(matches)} rows for {staff_id}")
        return matches

    def wait_for_rows_loaded(self, timeout: float = 240.0) -> int:
        """QuickHR loads the schedule slowly. Wait until rows appear and their number stops changing."""
        settle = self.rows_settle
        self.log("Waiting for the schedule to finish loading (this can take a while)...")
        started = time.monotonic()
        deadline = started + timeout
        last, stable_since, said = -1, time.monotonic(), 0.0
        while time.monotonic() < deadline:
            try:
                count = self._row_count()
            except WebDriverException:
                count = -1
            now = time.monotonic()
            if count != last:
                last, stable_since = count, now
            elif count > 0 and now - stable_since >= settle:
                self.log(f"Schedule loaded: {count} rows")
                return count
            if count == 0 and now - started > self.empty_timeout:
                self.log("No staff rows on the schedule yet")
                return 0
            if now - said > 15:
                self.log(f"Still loading... {max(count, 0)} rows so far")
                said = now
            time.sleep(0.5)
            self._snap()
        self.log(f"Schedule still loading after {int(timeout)} s; continuing with {max(last, 0)} rows")
        return max(last, 0)

    _SCROLL_JS = """
        var where = arguments[0], best = null, most = 0;
        document.querySelectorAll('*').forEach(function (e) {
          var oy = getComputedStyle(e).overflowY;
          if ((oy === 'auto' || oy === 'scroll') && e.scrollHeight > e.clientHeight + 20) {
            var n = e.querySelectorAll('tr').length;
            if (n > most) { most = n; best = e; }
          }
        });
        var page = document.scrollingElement || document.documentElement;
        [best, page].forEach(function (box) {
          if (!box) return;
          if (where === 'top') box.scrollTop = 0;
          else if (where === 'nudge') box.scrollTop = Math.max(box.scrollTop - 400, 0);
          else box.scrollTop = box.scrollHeight;
        });"""

    def _picker_value(self) -> str:
        picker = self._one(self.d, S.css("date_picker"))
        return (picker.get_attribute("value") or "") if picker is not None else ""

    def load_all_rows(self) -> int:
        """QuickHR adds about 20 staff rows each time the page reaches the bottom. Scroll until no more come.

        Done once per week (again only if the page was reloaded), so every later lookup is instant.
        """
        week, count = self._picker_value(), self._row_count()
        if week and self._all_rows[0] == week and count >= self._all_rows[1]:
            return count
        self.log(f"Loading every staff row for {'' if self.in_month_view else 'the week of '}{week} "
                 "(scrolling down until no more appear)...")
        quiet = 0
        while quiet < 3:  # QuickHR sometimes pauses for several seconds between batches
            self.d.execute_script(self._SCROLL_JS, "nudge")  # move up a little first so the page sees a scroll
            self.d.execute_script(self._SCROLL_JS, "bottom")
            deadline = time.monotonic() + self.more_rows_wait
            grew = False
            while time.monotonic() < deadline:
                time.sleep(0.5)
                self._snap()
                now = self._row_count()
                if now > count:
                    count, grew = now, True
                    break
            quiet = 0 if grew else quiet + 1
            if grew and count % 100 < 20:
                self.log(f"  {count} rows so far")
        self.d.execute_script(self._SCROLL_JS, "top")
        self._all_rows = (week, count)
        self.log(f"All {count} staff rows loaded")
        return count

    def _row(self, staff_id: str, name: str) -> WebElement:
        rows = self._rows_for(staff_id, name)
        if not rows:
            self.load_all_rows()  # instant when this week is already fully loaded
            rows = self._rows_for(staff_id, name)
        if len(rows) != 1:
            shown = self._picker_value() if self.in_month_view else f"the week of {self._picker_value()}"
            raise NotListed(f"{name or staff_id} ({staff_id}) is not on the QuickHR schedule for {shown} "
                            f"(checked all {self._row_count()} rows)")
        if staff_id not in self._announced:
            self._announced.add(staff_id)
            self.log(f"Found {self.known_name(staff_id) or name} ({staff_id}) on the schedule")
        self.d.execute_script("arguments[0].scrollIntoView({block: 'center'});", rows[0])
        return rows[0]

    # The employee picker is only used to read names when the page shows no rows at all.
    def _picker_scope(self) -> WebElement:
        """The first header cell, re-resolved each time because the picker may re-render it."""
        header = self._wait(lambda: self._header_row(8, 32), what="calendar header")
        return self._visible(header, "th")[0]

    def _open_picker(self) -> None:
        first = self._picker_scope()
        toggle = self._one(first, S.css("employee_picker")) or self._one(
            first, ".//*[normalize-space(text())='-- Select Employees --']", By.XPATH)
        if toggle is None:
            raise ItemProblem("employee picker not found in the first column header")
        self._click_filter(toggle)
        self._pause()

    def _close_picker(self) -> None:
        header = self._wait(lambda: self._header_row(8, 32), what="calendar header")
        self._click_filter(self._visible(header, "th")[2])  # clicking a day heading dismisses the picker
        self._pause()

    def _pause(self, seconds: float | None = None) -> None:
        """Small human-speed pause so React can settle and the operator can follow along."""
        time.sleep(self.step_pause if seconds is None else seconds)
        self._snap()

    def _outline(self, reason: str) -> None:
        """Log the page structure around the employee list, with no names or IDs, to help fix selectors."""
        try:
            info = self.d.execute_script("""
                function shape(e, depth) {
                  if (!e || depth > 3) return '';
                  var tag = e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
                            (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\\s+/).slice(0, 3).join('.') : '');
                  var kids = Array.prototype.slice.call(e.children, 0, 4).map(function (c) { return shape(c, depth + 1); });
                  return tag + (kids.length ? '[' + kids.join(', ') + ']' : '');
                }
                var rows = document.querySelectorAll('tr');
                var body = Array.prototype.filter.call(rows, function (r) { return r.querySelector('td'); });
                var inputs = Array.prototype.map.call(document.querySelectorAll('input'), function (i) {
                  return (i.id || '') + ':' + (i.type || '') + ':' + (i.getAttribute('placeholder') || '') + ':' + (i.offsetParent ? 'shown' : 'hidden');
                });
                return {rows: rows.length, bodyRows: body.length,
                        firstHeaderCell: shape(document.querySelector('tr th'), 0),
                        firstRowFirstCell: body.length ? shape(body[0].children[0], 0) : '',
                        inputs: inputs.slice(0, 15)};
            """)
            self.log(f"Page outline ({reason}): {info}")
        except WebDriverException:
            pass

    def _cell(self, staff_id: str, name: str, day: date) -> WebElement:
        if self.month_view_first:
            self.in_month_view = True
        if not self.in_month_view:
            mapping = self.show_week(day)
            # Load the whole list first: rows added while hovering a shift re-draw the table and hide its "+".
            self.load_all_rows()
            try:
                return self._day_cell(self._row(staff_id, name), mapping, day)
            except NotListed as exc:
                if not self.month_view_fallback:
                    raise
                self.log(f"{exc}. Week View leaves some people out, so the rest of the run uses Month View")
                self.in_month_view = True
        self.use_month_view()
        self._ensure_staff_filter()
        mapping = self.show_month(day)
        self.load_all_rows()
        cell = self._day_cell(self._row(staff_id, name), mapping, day)
        # A month is wider than the window: bring the day into view so the mouse can reach it.
        self.d.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", cell)
        return cell

    def _day_cell(self, row: WebElement, mapping: dict[date, int], day: date) -> WebElement:
        cells = self._visible(row, "./td|./th", By.XPATH)
        if len(cells) != len(mapping) + 1:
            raise SafetyStop(f"unexpected row layout ({len(cells)} cells for {len(mapping)} days)")
        return cells[1 + mapping[day]]

    # --- cards -------------------------------------------------------------------------------------
    def _cards_in(self, cell: WebElement) -> list[WebElement]:
        return self._visible(cell, S.css("card"))

    def read_cards(self, staff_id: str, name: str, day: date) -> list[Card]:
        for attempt in range(3):
            try:
                cell = self._cell(staff_id, name, day)
                cards = []
                for element in self._cards_in(cell):
                    def part(selector: str) -> str:
                        found = element.find_elements(By.CSS_SELECTOR, selector)
                        return _text(found[0]) if len(found) == 1 else ""
                    cards.append(Card(part(S.css("card_project")), part(S.css("card_shift")), part(S.css("card_hours"))))
                visible_text = clean(cell.text)  # rendered text only; hidden toolbars and icons are ignored
                if not cards and (cell.find_elements(By.CSS_SELECTOR, "h3, h4") or visible_text):
                    cards.append(Card("", "", visible_text))  # unknown contents: block
                return cards
            except StaleElementReferenceException:
                if attempt == 2:
                    raise
        return []

    # --- add popup ---------------------------------------------------------------------------------
    def open_add(self, staff_id: str, name: str, day: date, anchor: int | None) -> None:
        if self.popup_open():
            raise ItemProblem("a popup is already open")
        for attempt in range(2):
            try:
                self._open_add_once(staff_id, name, day, anchor)
                break
            except StaleElementReferenceException:
                if self.popup_open():
                    break  # it opened before the element went stale
                if attempt == 1:
                    raise ItemProblem("cell kept changing while opening Add")
        self._wait(lambda: self._one(self.d, S.css("popup")), timeout=20, what="schedule popup")
        if self._wait_for_popup_date(day):
            return
        # QuickHR sometimes opens the box before it knows the date: close it, let the page settle, try once more.
        self.log(f"The add box opened without its date; closing it and trying {day:%d %b} again")
        self.close_popup()
        self.wait_for_rows_loaded()
        self._open_add_once(staff_id, name, day, anchor)
        self._wait(lambda: self._one(self.d, S.css("popup")), timeout=20, what="schedule popup")
        if not self._wait_for_popup_date(day):
            raise ItemProblem("the add box opened without its date twice")

    def _wait_for_popup_date(self, day: date, timeout: float = 30.0) -> bool:
        """Wait until the popup heading shows the date (e.g. 'Schedule for Sat, 19 Dec')."""
        wanted = key(f"schedule for {day:%a, %d %b}")

        def ready():
            popup = self._one(self.d, S.css("popup"))
            return popup is not None and any(key(h.text).endswith(wanted) for h in self._visible(popup, "h3"))
        try:
            self._wait(ready, timeout=timeout, what="date in the add box")
            return True
        except ItemProblem:
            return False

    def _open_add_once(self, staff_id: str, name: str, day: date, anchor: int | None) -> None:
        cell = self._cell(staff_id, name, day)
        self.d.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", cell)
        button = None
        if anchor is not None:
            # Hover the existing shifts one at a time (starting with the anchor) and use that card's own "+".
            cards = self._cards_in(cell)
            order = [anchor, *[i for i in range(len(cards)) if i != anchor]] if anchor < len(cards) else []
            for index in order:
                def card_plus(index=index):
                    cards = self._cards_in(cell)
                    if index >= len(cards):
                        return False
                    ActionChains(self.d).move_to_element(cards[index]).perform()  # hover again on every check
                    ready = [b for b in cards[index].find_elements(By.CSS_SELECTOR, S.css("card_add_button"))
                             if b.is_displayed() and b.is_enabled()]
                    return ready[0] if len(ready) == 1 else False
                try:
                    button = self._wait(card_plus, timeout=6, what="add button on existing shift")
                    self.log(f"Adding next to existing shift {index + 1} of {len(cards)}")
                    break
                except ItemProblem:
                    continue
        if button is None:
            ActionChains(self.d).move_to_element(cell).perform()

            def plus():
                own = [b for b in cell.find_elements(By.CSS_SELECTOR, S.css("empty_add_button"))
                       if not b.find_elements(By.XPATH, _CARD_ANCESTOR)]
                if len(own) != 1:
                    return False
                # QuickHR only shows this "+" while the mouse is over the button area itself.
                try:
                    ActionChains(self.d).move_to_element(own[0]).perform()
                except WebDriverException:  # no size yet: hover the cell instead
                    ActionChains(self.d).move_to_element(cell).perform()
                return own[0] if own[0].is_displayed() and own[0].is_enabled() else False
            try:
                button = self._wait(plus, timeout=8, what="add button")
            except ItemProblem as exc:
                where = "on the occupied cell" if anchor is not None else "on the empty cell"
                raise AddUnavailable(f"add button not found {where}") from exc
        self._pause()
        self._click_add(button)

    def _click_add(self, button: WebElement) -> None:
        """Click this exact "+" button. If QuickHR hides it again as the mouse arrives, send the click to the
        button itself (never to whatever is on top of it); the popup is fully checked afterwards."""
        try:
            ActionChains(self.d).move_to_element(button).perform()  # keep the toolbar open
        except WebDriverException:
            pass
        try:
            button.click()
        except (ElementClickInterceptedException, ElementNotInteractableException):
            self.log("The + button moved as the mouse arrived; clicking it directly")
            self.d.execute_script("arguments[0].click();", button)

    def select_template(self, item: PlannedAssignment) -> None:
        popup = self._popup()
        field = self._wait(lambda: self._one(popup, S.css("popup_combobox")), what="template field")
        field.click()
        field.send_keys(item.template_name)

        def option():
            menu_id = field.get_attribute("aria-controls")
            scope = popup
            if menu_id:
                menus = self.d.find_elements(By.ID, menu_id)
                scope = menus[0] if menus else popup
            options = self._visible(scope, S.css("popup_option"))
            if not options:  # older React Select: deepest exact element
                exact = [e for e in self._visible(scope, "div, span") if option_matches(e.text, item.label)]
                options = [e for e in exact if not any(option_matches(k.text, item.label) for k in self._visible(e, "div, span"))]
            hits = [o for o in options if option_matches(o.text, item.label)]
            if len(hits) > 1:
                raise ItemProblem(f"{len(hits)} dropdown options equal {item.label!r}")
            return hits[0] if hits else False

        try:
            choice = self._wait(option, timeout=10, what="template option")
        except ItemProblem as exc:
            raise ItemProblem(f"no dropdown option equals {item.label!r}") from exc
        choice.click()
        self._wait(lambda: option_matches(self._selected_label(popup), item.label), timeout=10, what="selected template")

    def _selected_label(self, popup: WebElement) -> str:
        values = self._visible(popup, S.css("popup_selected_value"))
        return _text(values[0]) if len(values) == 1 else ""

    def _field_value(self, popup: WebElement, label: str) -> str:
        inputs = [e for e in popup.find_elements(By.CSS_SELECTOR, "input, textarea")
                  if key(e.accessible_name or "") == key(label)]
        if len(inputs) == 1:
            return clean(inputs[0].get_attribute("value") or "")
        for lab in popup.find_elements(By.TAG_NAME, "label"):
            if key(lab.text) == key(label) and lab.get_attribute("for"):
                found = popup.find_elements(By.ID, lab.get_attribute("for"))
                if len(found) == 1:
                    return clean(found[0].get_attribute("value") or "")
        return ""

    def popup_state(self) -> PopupState:
        popup = self._popup()
        headings = [_text(h) for h in self._visible(popup, "h3") if "schedule for" in key(h.text)]
        boxes = [b for b in popup.find_elements(By.CSS_SELECTOR, "input[type=checkbox]")
                 if key(b.accessible_name or "") == key(S.NOTIFICATIONS_LABEL)]
        assign = self._exact_text(popup, "button", S.ASSIGN_TEXT)
        selected = self._selected_label(popup)
        return PopupState(
            heading=headings[0] if len(headings) == 1 else "",
            selected_label=selected,
            in_time=self._field_value(popup, "In Time"),
            out_time=self._field_value(popup, "Out Time"),
            break_value=self._field_value(popup, "Break"),
            supervisor=self._field_value(popup, "Supervisor"),
            notifications_checked=boxes[0].is_selected() if len(boxes) == 1 else None,
            assign_available=bool(assign and assign.is_enabled()),
        )

    def click_assign(self) -> None:
        button = self._exact_text(self._popup(), "button", S.ASSIGN_TEXT)
        if button is None or not button.is_enabled():
            raise ItemProblem("Assign button not available")
        button.click()  # exactly once; never retried here

    def wait_after_assign(self, timeout: float) -> tuple[str, str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                popups = self._visible(self.d, S.css("popup"))
                if not popups:
                    return "CLOSED", ""
                errors = [clean(e.text) for e in self._visible(popups[0], S.css("popup_error")) if clean(e.text)]
                if errors:
                    return "ERROR", errors[0][:200]
            except WebDriverException:
                pass
            time.sleep(0.3)
        return "TIMEOUT", ""

    def close_popup(self) -> None:
        """Close without saving: Cancel/Close, else Escape, else reload the Schedule page."""
        if not self.popup_open():
            return
        popup = self._popup()
        for text in S.CLOSE_TEXTS:
            button = self._exact_text(popup, "button", text)
            if button is not None:
                button.click()
                break
        else:
            closers = self._visible(popup, "[aria-label='Close'], [aria-label='close'], button.close")
            if len(closers) == 1:
                closers[0].click()
            else:
                ActionChains(self.d).send_keys(Keys.ESCAPE).perform()
        try:
            self._wait(lambda: not self.popup_open(), timeout=4, what="popup to close")
        except ItemProblem:
            self.log("Popup did not close; reloading the Schedule page (nothing saved)")
            self.open_schedule()

    # --- read-only discovery -----------------------------------------------------------------------
    def discover_employees(self) -> Directory:
        table = self._discover_from_rows()
        if table.employees:
            return table
        self.log("No staff rows readable on the page; reading the employee picker instead")
        directory = Directory(source="QuickHR employee picker (read-only)", complete=False)
        self._open_picker()
        seen: dict[str, str] = {}
        stable = 0
        for _ in range(60):
            before = len(seen)
            scope = self._picker_scope()
            for box in scope.find_elements(By.CSS_SELECTOR, "input[type=checkbox]"):
                employee = parse_picker_label(box.accessible_name or "")
                if employee:
                    seen.setdefault(employee.staff_id, employee.name)
            lists = [e for e in self._visible(scope, "ul, [role=listbox], .dropdown-content, .options")
                     if int(e.get_attribute("scrollHeight") or 0) > int(e.get_attribute("clientHeight") or 0)]
            for element in lists:
                self.d.execute_script("arguments[0].scrollTop = arguments[0].scrollHeight;", element)
            stable = stable + 1 if len(seen) == before else 0
            if stable >= 3:
                break
            time.sleep(0.3)
        self._close_picker()
        directory.employees = [Employee(i, n) for i, n in sorted(seen.items(), key=lambda kv: kv[1].casefold())]
        directory.problems.append("Read from the picker list; confirm the count matches QuickHR before relying on it")
        return directory

    def _discover_from_rows(self) -> Directory:
        """Read name (h4) and ID (p) from the first cell of every schedule row, after loading them all."""
        self.wait_for_rows_loaded()
        self.load_all_rows()
        seen: dict[str, str] = {}
        for _, _lines, heads, paras in self._row_snapshot():
            if len(heads) == 1 and paras:
                staff_id = next((i for i in paras if " " not in i), "")
                if staff_id and seen.get(staff_id, heads[0]) == heads[0]:
                    seen[staff_id] = heads[0]
        self.log(f"Read {len(seen)} staff from the schedule rows")
        directory = Directory(source="QuickHR schedule page (read-only)", complete=False)
        directory.employees = [Employee(i, n) for i, n in sorted(seen.items(), key=lambda kv: kv[1].casefold())]
        directory.problems.append("Read from the rows shown on the Schedule page; people not shown there are missing")
        return directory
