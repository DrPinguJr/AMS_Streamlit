"""Every QuickHR locator in one place, with how much evidence backs it.

VERIFIED   seen working in the interactive walkthrough or Chrome Inspect evidence
UNVERIFIED inferred; confirm with a read-only validation run before trusting writes
"""

from __future__ import annotations

BASE_URL = "https://sg.quickhr.co/"
SCHEDULE_URL = "https://sg.quickhr.co/timesheet-module/schedule/"
PROFILE_PATH = "/view_profile.php"

COMPANY_ID = "sel_244537"
COMPANY_NAME = "Antares Management Services Pte Ltd"
SANDBOX_COMPANY_ID = "sel_249133"  # must never be selected

SELECTORS: dict[str, tuple[str, str]] = {
    # name: (css selector, evidence)
    "password_login_link": ('a[href="#password_login"]', "VERIFIED"),
    "login_email": ("#inputName", "VERIFIED"),
    "login_password": ("#inputPassword", "VERIFIED"),
    "login_submit": ("#validate_login_lb", "VERIFIED"),
    "otp_input": ('[id="2fa"]', "UNVERIFIED"),
    "otp_submit": ("#codeSubmit", "UNVERIFIED"),
    "login_error": (".alert-danger, .error-msg, #login_error", "UNVERIFIED"),
    "view_select": ("#contentViewOptions", "VERIFIED"),
    "date_picker": ("#schDatePicker", "VERIFIED"),
    # Actual QuickHR spelling: "schdeule".
    "week_prev": (".hNT-schdeuleDatepickerPrev", "VERIFIED"),
    "week_next": (".hNT-schdeuleDatepickerNext", "VERIFIED"),
    "employee_picker": (".dropdown-container", "VERIFIED"),
    "employee_search": ('input[placeholder="Search"]', "VERIFIED"),
    "search_go": (".searchGo_btn", "VERIFIED"),
    "day_cell": ("td.ui-droppable", "VERIFIED"),
    "card": ("div.drag.details", "VERIFIED"),
    "card_project": ("h3.details-task", "VERIFIED"),
    "card_shift": ("h4.detail-shift", "VERIFIED"),
    "card_hours": ("div.details-uren", "VERIFIED"),
    "card_add_button": ("div.opt-add.sch-add button.sch-add", "VERIFIED (saving a second shift is untested)"),
    "empty_add_button": ("button.sch-add", "VERIFIED"),
    "popup": ("[role=tooltip]", "VERIFIED"),
    "popup_combobox": ('input[role=combobox], input[id^="react-select-"][id$="-input"]', "VERIFIED"),
    "popup_option": ('[role=option], [id*="-option-"]', "VERIFIED (read-only test run, 8 Dec 2026)"),
    "popup_selected_value": ('[class*="singleValue"], [class*="single-value"]', "VERIFIED (read-only test run, 8 Dec 2026)"),
    "popup_error": ('[role=alert], .alert-danger, .error, .invalid-feedback', "UNVERIFIED"),
}

# The toolbar employee search is the WRONG control and is never used.
WRONG_EMPLOYEE_SEARCH = "#react-select-2-input"

POPUP_FIELDS = ("In Time", "Out Time", "Break", "Supervisor")
NOTIFICATIONS_LABEL = "Send Notifications"
ASSIGN_TEXT = "Assign"
CLOSE_TEXTS = ("Cancel", "Close")
SCHEDULE_TEMPLATE_TEXT = "Schedule Template"
WEEK_VIEW = "Week View"
MONTH_VIEW = "Month View"  # verified 9 Dec 2026: same rows and cells as Week View, one column per day


def css(name: str) -> str:
    return SELECTORS[name][0]


def unverified() -> list[tuple[str, str, str]]:
    return [(name, sel, ev) for name, (sel, ev) in SELECTORS.items() if not ev.startswith("VERIFIED")]
