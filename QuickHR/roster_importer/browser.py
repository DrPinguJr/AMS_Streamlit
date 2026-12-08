"""Selenium adapter for the QuickHR Schedule page (Week View only).

Locators live in ``selectors``. Every read is bounded; stale elements are
re-resolved; nothing falls back to arbitrary global buttons. The only writing
call is ``click_assign`` and only the runner decides when to make it.
"""

from __future__ import annotations

import os
import platform
import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import date

from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException, StaleElementReferenceException, TimeoutException, WebDriverException,
)
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select, WebDriverWait

from . import selectors as S
from .cells import Card, PopupState, map_week
from .identity import Directory, Employee, parse_picker_label
from .planner import PlannedAssignment
from .runner import AddUnavailable, ItemProblem, SafetyStop
from .templates import option_matches
from .text import clean, key

_IGNORED = (StaleElementReferenceException, NoSuchElementException)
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
    def __init__(self, company_id: str = S.COMPANY_ID, headless: bool = False, wait_seconds: float = 20.0,
                 log: Callable[[str], None] | None = None, base_url: str = S.BASE_URL,
                 schedule_url: str = S.SCHEDULE_URL):
        if company_id == S.SANDBOX_COMPANY_ID:
            raise SafetyStop("The sandbox company must never be selected")
        if headless and base_url == S.BASE_URL:
            raise SafetyStop("QuickHR runs always use a visible Chrome window")
        self.company_id = company_id
        self.headless = headless
        self.wait_seconds = wait_seconds
        self.log = log or (lambda _msg: None)
        self.base_url = base_url
        self.schedule_url = schedule_url
        self.driver: webdriver.Chrome | None = None
        self._profile: str | None = None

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
        binary, driver_path = chromium_paths()
        if binary:
            options.binary_location = binary
        service = Service(executable_path=driver_path) if driver_path else Service()
        self.driver = webdriver.Chrome(options=options, service=service)
        self.driver.set_page_load_timeout(60)

    def quit(self) -> None:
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
        try:
            return WebDriverWait(self.d, timeout or self.wait_seconds, poll_frequency=0.25,
                                 ignored_exceptions=_IGNORED).until(lambda _d: condition())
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
        self._wait(self._week_map, what="seven week headings")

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
    def _header_row(self) -> WebElement | None:
        rows = [r for r in self._visible(self.d, "tr") if len(self._visible(r, "th")) == 8]
        return rows[0] if len(rows) == 1 else None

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
            control = S.css("week_next") if day > max(mapping) else S.css("week_prev")
            self._wait(lambda: self._one(self.d, control), what="week arrow").click()
            try:
                self._wait(lambda: self._one(self.d, S.css("date_picker")).get_attribute("value") != old,
                           timeout=15, what="week change")
            except ItemProblem as exc:
                raise SafetyStop("week navigation made no progress") from exc
        raise SafetyStop("week navigation limit reached")

    # --- employee row ------------------------------------------------------------------------------
    def _rows_for(self, staff_id: str, name: str) -> list[WebElement]:
        matches = []
        for tr in self._visible(self.d, "tr"):
            tds = tr.find_elements(By.XPATH, "./td")
            if not tds:
                continue
            first = tds[0]
            if not any(clean(p.text) == staff_id for p in first.find_elements(By.TAG_NAME, "p")):
                continue
            if not any(key(h.text) == key(name) for h in first.find_elements(By.TAG_NAME, "h4")):
                raise ItemProblem(f"row for {staff_id} shows a different name")
            matches.append(tr)
        if len(matches) > 1:
            raise ItemProblem(f"{len(matches)} rows for {staff_id}")
        return matches

    def _picker_scope(self) -> WebElement:
        """The first header cell, re-resolved each time because the picker may re-render it."""
        header = self._wait(self._header_row, what="calendar header")
        return self._visible(header, "th")[0]

    def _open_picker(self) -> None:
        first = self._picker_scope()
        toggle = self._one(first, S.css("employee_picker")) or self._one(
            first, ".//*[normalize-space(text())='-- Select Employees --']", By.XPATH)
        if toggle is None:
            raise ItemProblem("employee picker not found in the first column header")
        toggle.click()

    def _close_picker(self) -> None:
        header = self._wait(self._header_row, what="calendar header")
        self._visible(header, "th")[2].click()  # clicking a day heading dismisses the picker

    def _filter_employee(self, staff_id: str, name: str) -> None:
        self._open_picker()
        search = self._wait(lambda: self._one(self._picker_scope(), S.css("employee_search")), what="picker search")
        self._fill(search, name)
        label = f"{name} ({staff_id})"

        def choice():
            boxes = [e for e in self._picker_scope().find_elements(By.CSS_SELECTOR, "input[type=checkbox]")
                     if key(e.accessible_name or "") == key(label)]
            if len(boxes) > 1:
                raise ItemProblem(f"{len(boxes)} picker entries named {label}")
            return boxes[0] if boxes else False

        try:
            box = self._wait(choice, timeout=15, what="picker entry")
        except ItemProblem as exc:
            self._close_picker()
            raise ItemProblem(f"'{label}' not found in the employee picker (list may be virtualised); review identity") from exc
        if not box.is_selected():
            target = box if box.is_displayed() else box.find_element(By.XPATH, "ancestor::label[1]")
            target.click()
        self._close_picker()
        self._wait(lambda: self._one(self.d, S.css("search_go")), what="Go button").click()
        self._wait(lambda: self._rows_for(staff_id, name), what=f"row for {staff_id}")

    def _row(self, staff_id: str, name: str) -> WebElement:
        rows = self._rows_for(staff_id, name)
        if not rows:
            self._filter_employee(staff_id, name)
            rows = self._rows_for(staff_id, name)
        if len(rows) != 1:
            raise ItemProblem(f"employee row for {staff_id} not found")
        return rows[0]

    def _cell(self, staff_id: str, name: str, day: date) -> WebElement:
        mapping = self.show_week(day)
        cells = self._visible(self._row(staff_id, name), "./td", By.XPATH)
        if len(cells) != 8:
            raise SafetyStop(f"unexpected row layout ({len(cells)} cells)")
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
        self._wait(lambda: self._one(self.d, S.css("popup")), timeout=10, what="schedule popup")

    def _open_add_once(self, staff_id: str, name: str, day: date, anchor: int | None) -> None:
        cell = self._cell(staff_id, name, day)
        self.d.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", cell)
        if anchor is None:
            ActionChains(self.d).move_to_element(cell).perform()

            def plus():
                ready = [b for b in cell.find_elements(By.CSS_SELECTOR, S.css("empty_add_button"))
                         if not b.find_elements(By.XPATH, _CARD_ANCESTOR) and b.is_displayed() and b.is_enabled()]
                return ready[0] if len(ready) == 1 else False
            try:
                button = self._wait(plus, timeout=10, what="add button")
            except ItemProblem as exc:
                raise AddUnavailable("add button not found on the empty cell") from exc
        else:
            cards = self._cards_in(cell)
            if anchor >= len(cards):
                raise ItemProblem("anchor card disappeared")
            target = cards[anchor]
            ActionChains(self.d).move_to_element(target).perform()

            def plus():
                ready = [b for b in target.find_elements(By.CSS_SELECTOR, S.css("card_add_button"))
                         if b.is_displayed() and b.is_enabled()]
                return ready[0] if len(ready) == 1 else False
            try:
                button = self._wait(plus, timeout=10, what="add button on existing card")
            except ItemProblem as exc:
                raise AddUnavailable("add control on the existing card did not appear") from exc
        button.click()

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
