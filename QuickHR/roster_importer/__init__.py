"""Roster importer: turn the GBTB roster workbook into reviewed QuickHR schedule assignments.

Layers, each importable without Streamlit or Selenium:

- ``text``       conservative normalisation shared by every layer
- ``templates``  the exact QuickHR template allowlist
- ``rules``      date exceptions and role/period -> template mapping
- ``parser``     read-only workbook parsing into source slots
- ``identity``   employee directory, reviewed aliases, resolution
- ``planner``    group by employee/day and build planned assignments
- ``approval``   frozen approval digest
- ``journal``    pending / in-flight / terminal execution journal
- ``cells``      pure decisions about existing QuickHR cards and popups
- ``runner``     job runner (offline preview, read-only validation, live apply)
- ``selectors``  every QuickHR DOM locator in one place
- ``browser``    Selenium adapter
- ``export``     CSV/XLSX reconciliation reports with formula escaping
- ``config``     secrets loading and redacted configuration check
"""
