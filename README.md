# AMS Workspace

A Streamlit app for generating AMS contracts and everyday HR tools.

| Section | Tools |
|---|---|
| Contracts | One page for CFS (REB, GBTB), COS (GBTB), Letter of Appointment, Service Agreement, or any uploaded template — for one person or a whole list |
| QuickHR | Roster Importer: GBTB roster workbook → reviewed QuickHR schedule assignments (see `QuickHR/README.md`) |

Every page is registered once in `workspace_pages.py`; both the sidebar and the
home page are built from it. Older tools (BlueSG, TenderBoard, WhatsApp, etc.)
live in `archive/` — see `archive/README.md`.

## Run On macOS

Python 3.10 or newer is required. The built-in macOS `python3` is 3.9, so
install a newer one first:

```bash
brew install python@3.12
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
REQUIRE_LOGIN=0 .venv/bin/streamlit run app.py
```

Outside Windows the app asks for `APP_PASSWORD` by default (the Cloud login
gate). `REQUIRE_LOGIN=0` turns that off for local use.

## Run On Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Streamlit normally opens a browser automatically; otherwise open
http://localhost:8501. Stop it with `Ctrl+C`. If `.venv` breaks, delete it and
repeat the setup.

## Run The Tests

```bash
.venv/bin/python -m pytest
```

`tests/test_page_smoke.py` loads every page in `workspace_pages.py` on a fresh
session, so a page that crashes on first load fails the suite.

## Contracts

Templates live in `Contracts/templates/`. Each one is described in
`Contracts/document_profiles.py` (labels, sections, defaults, and which fields
change per person); the page in `Contracts/pages/Contract_Generator.py` is
built from those profiles. A `<field>_words` placeholder next to `<field>` is
filled in automatically (e.g. 3,500.00 → Three Thousand Five Hundred).

To add a contract: commit the `.docx` into `Contracts/templates/<Folder>/` and
add a `DocumentProfile` for it. `tests/test_contract_parity.py` checks the page
produces the same text as the original dedicated generators.

Contract PDF generation uses an invisible Microsoft Word instance on Windows
and LibreOffice in headless mode on Linux (Streamlit Community Cloud). DOCX
generation works even when no PDF converter is installed.

## Streamlit Community Cloud

Cloud installs Python packages from `requirements.txt` and Linux packages from
`packages.txt` (LibreOffice, for PDFs; package names only, no comments). The
QuickHR Roster Importer writes to QuickHR only from your Mac (double-click
`Start QuickHR.command`), never from Cloud. Set `APP_PASSWORD` in the app's Advanced settings, plus the
`QUICKHR_*` keys for the roster importer — see `.streamlit/secrets.toml.example`
and `QuickHR/README.md`.

If the deploy's apt step fails (this happened platform-wide on 2026-09-09:
https://discuss.streamlit.io/t/apt-get-fails-on-community-cloud-bullseye-security-release-file-expired-all-apps-with-packages-txt/122420),
temporarily delete `packages.txt` to unblock the app; only PDF output is lost.
