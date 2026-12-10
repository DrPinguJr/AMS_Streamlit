# QuickHR Roster Importer

## The easy way (on your Mac)

1. Double-click **Start QuickHR** (on the Desktop, or `Start QuickHR.command` in this folder).
   The first time, a Terminal window asks for your QuickHR email and password and whether writing
   is allowed. They are saved only on this Mac in `.streamlit/secrets.toml`.
2. The page opens at <http://localhost:8501/roster-importer>.
3. Upload the roster (with its **Employee Map** sheet) → press **Test run** → tick the three confirmations
   in order → press **▶ Add N shifts to QuickHR**.
4. Chrome opens on your screen and you watch it add each shift. Download the Excel report at the end.

If a shift is renamed in QuickHR (**Manage Shifts**), press **✏️ Shift names** at the top right of the page
and type the new name exactly as QuickHR shows it. Shifts are picked by their exact name, so an old name makes
those shifts fail ("no dropdown option equals …"). Times can't be changed there. On a Mac or PC the names are
remembered in `.quickhr_local/`; on the website they last until the app restarts.

On a Mac, QuickHR runs always use a visible Chrome window.

## On a Windows PC (other staff)

1. On the website's Roster Importer page, press **💻 Run on your PC → Download (zip)** and unzip it anywhere
   the user can write (or copy this whole folder onto the PC).
   Google Chrome must be installed.
2. Double-click **Start QuickHR.bat**. The first time it downloads Python and the packages into the folder
   (a few minutes, no admin rights needed), then asks for **that person's own QuickHR login** in the black
   window (saved only on that PC, in `.streamlit\secrets.toml`).
3. The page opens at <http://localhost:8501/roster-importer> and Chrome opens on that PC, exactly as on the Mac.
   Keep the black window open while working; closing it stops the app.

To change the saved login, double-click **Change QuickHR login.bat**. If Windows shows "Windows protected your
PC", choose **More info → Run anyway** (the file came from a download). Updates: replace the folder with a newer
copy, keeping `.streamlit\secrets.toml` and `.quickhr_local\` (or, if Git is installed and the folder is a clone,
the launcher updates itself). The Windows launcher has not been tried on a real Windows PC yet.

## On the website (Streamlit Community Cloud)

The same page works on the website. Chrome runs hidden on Streamlit's server (Chromium from
`packages.txt`), and the page shows a live picture of it every couple of seconds while it works.
The picture is never saved. Setup: **Manage app → Settings → Secrets**, add the four `QUICKHR_*`
keys (see below), save, reboot. Keep the browser tab open until the run finishes.
Cloud containers usually cannot start Chromium's sandbox; when that happens the app retries
without it (logged as "retrying without it"). The hidden browser only ever visits QuickHR.
QuickHR may show an OTP prompt (use the code box), a CAPTCHA or block the server's IP; if so,
run from the Mac instead.
To change the saved login, double-click **Change QuickHR login.command**. Keep the Terminal window
open while you work; closing it stops the app. The staff list and name matches are remembered in
`.quickhr_local/` on this Mac (never uploaded to GitHub).

The rest of this document describes the advanced page and deployment details.

Streamlit page: **AMS Workspace → QuickHR → Roster Importer** (`QuickHR/pages/Roster_Importer.py`,
URL path `/roster-importer`). The app entrypoint is `app.py`.

It reads the GBTB roster workbook in memory, builds a reviewed plan of QuickHR schedule
assignments, validates it read-only in QuickHR, and only writes after you freeze an approval
and press **Apply selected** with live mode enabled.

```
upload → parse (offline) → identities → review/select → preview → read-only validation
       → freeze approval → Apply selected → per-item results → reconciliation report + checkpoint
```

## Where to enter secrets

Never paste credentials into chat, code, URLs, issues or exported files.

1. **GitHub** only stores source code. GitHub Actions repository secrets are visible only to
   workflows that explicitly use them, and they do **not** reach Streamlit Community Cloud. No
   GitHub secret is needed to deploy this app. Do not put QuickHR credentials into CI. (If a future
   workflow ever needs one: repository → Settings → Secrets and variables → Actions → New repository
   secret.)
2. **Streamlit Community Cloud**
   - New app: sign in at <https://share.streamlit.io> → Create app → choose the private repository,
     branch and entrypoint `app.py` → **Advanced settings** → paste the TOML below into **Secrets**
     → Deploy.
   - Existing app: workspace → app menu (⋮) → **Settings → Secrets** (or *Manage app → Settings →
     Secrets*) → paste/edit → Save → reboot the app if it does not pick up the change.
   - Before entering credentials or uploading HR data, open **Settings → Sharing** and make sure
     the app is private and viewable only by named, authorised operators. A private repository
     alone does not restrict who can open the app. Also keep the existing `APP_PASSWORD` gate set.
     Live apply is disabled on a hosted URL if that gate is off.
3. **Local Mac**: create `.streamlit/secrets.toml` in the repository root (it is git-ignored) and run
   the app (commands below). Only `.streamlit/secrets.toml.example` is committed. Environment
   variables with the same names work as a local fallback.
4. Exact TOML (top level, next to `APP_PASSWORD`):

```toml
QUICKHR_EMAIL = "replace locally"
QUICKHR_PASSWORD = "replace locally"
QUICKHR_COMPANY_ID = "sel_244537"
QUICKHR_ALLOW_LIVE = false
```

- Missing credentials still allow the offline preview.
- `QUICKHR_ALLOW_LIVE` must be a real TOML boolean (no quotes). `"false"`, `"true"`, `1` etc. are
  rejected and keep live mode off. As an environment variable only the exact string `true` enables it.
- `QUICKHR_COMPANY_ID` must be `sel_244537`. The sandbox `sel_249133` is refused.
- **Configuration check (redacted)** at the top of the page shows set/missing per key, the company
  ID and the live flag. It never shows the email or password.

**Enable live mode** only after preview and a clean read-only validation: change the last line to
`QUICKHR_ALLOW_LIVE = true`, save, reboot (Cloud) or restart (local). The flag on its own never
writes; you still need a frozen approval, two confirmations and the Apply button.
**Disable it again** straight after the run: set it back to `false` and save/restart.

## Run locally (macOS, recommended for live runs)

```bash
cd ~/AMS_Streamlit
.venv/bin/pip install -r requirements.txt
REQUIRE_LOGIN=0 .venv/bin/python -m streamlit run app.py
# open http://localhost:8501/roster-importer
```

QuickHR runs always open a visible Chrome window (headless is refused for QuickHR). The
browser uses a fresh temporary profile, so saved autofill is **not** used; credentials come from
secrets. If QuickHR asks for a verification code, type it into Chrome or into the code box the page
shows. Challenges are never bypassed.

## Preview one employee (no writes)

1. Upload the workbook. The sheet defaults to `Roster Dec 2026`; pick another month's roster sheet if needed.
2. Upload the private employee-directory CSV (`Staff ID`, `Full Name`) or press **Discover employees
   from QuickHR (read-only)**. Fix unresolved names with aliases (download the alias CSV to reuse it).
3. In **Review**, filter **Employees** to one person (and optionally one date), press **Select all
   READY shown**, check the **Exact write set** count.
4. **Preview selected** (offline), then **Validate selected in QuickHR** (opens the Add popup, checks
   heading, dropdown label, In/Out time and notifications, then closes without saving).
5. Only then: tick the acknowledgements → **Freeze approval** → enable live mode → tick
   "Write N assignments…" → **Apply selected**. Download the report and the checkpoint afterwards.

## Rules implemented

- Only the chosen roster sheet is read. Rows 2–3 are informational; row 4 is Team Lead; station rows
  are classified from column A labels (with row-number validation for the reference December
  layout); rows from "Open slots" down (standby, leave, summaries) are excluded.
- Markers (blank, N/A, NOT REQUIRED, OPEN, REHEARSAL, TBC, 0) are excluded. Multi-person cells,
  error values, merged assignment cells and formulas without cached values are quarantined.
  Commas never split a name.
- Per employee per date: Normal AM/PM/both → NAS/NPS/NFS (launch: NSAS/NSPS/NSFS); Mascot →
  MAS/MPS/MFS (launch both → MSS, launch half → blocked); Floater 3–5 → FAS and/or FPS as separate
  assignments (launch day only); Team Lead → TLFS. Mixed roles, duplicate periods and
  overlaps are blocked for review.
- Date rules are keyed by full ISO date and editable as JSON: 2026‑12‑16 manual only, 17–18 ordinary
  templates + `MANUAL_TIME_EDIT_REQUIRED` (with FOH contradiction flags), 19 launch.
- Breaks, supervisor, pay and remarks set in QuickHR are never changed.

## Run statuses

`READY`, `BLOCKED`, `PREVIEW`, `SKIPPED_EXISTING`, `ASSIGNED_VERIFIED`, `CONFLICT`, `NEEDS_MANUAL_ADD`,
`FAILED`, `UNKNOWN`, `CANCELLED`. `UNKNOWN` stops the run; the next run re-reads QuickHR for that
item before anything else and never blindly clicks Assign again. A cancelled run cannot undo
earlier saves.

## Journal, checkpoints and locking

Each write records intent in a journal file before Assign is clicked (system temp dir, per session,
deleted after 24 h or on **Clear this session's data**). Community Cloud storage is temporary:
**download the checkpoint after every live run** and import it later with **Import a checkpoint**.
Exactly-once execution after a crash is not guaranteed; that is why in-flight items come back as
`UNKNOWN` and are reconciled first. Runs are serialised per company with an in-process lock plus a
file lock, which is correct for one app replica only; do not run several replicas.

## Not verified live (read before the first real write)

Update 8 Dec 2026: a read-only Test run on the real QuickHR got through login, company selection,
week navigation, finding the employee row by staff ID, opening Add on an empty day, selecting
GBTB-MASCOT-FT, and reading In/Out time (10:00–21:00) and Break (60), then closed the popup
without saving. Days that already had a placeholder shift ("PJT - HELIO FITNESS", no shift name,
"-" hours) were skipped at the time; the simple page now adds next to them instead.
A later Test run (8 Dec 2026) checked all 9 shifts in the test roster across two weeks, opening the
add box on top of the placeholder shift each time, with the expected template, times and breaks.
Still unverified: actually clicking Assign (the first real save), OTP, and QuickHR's error messages.

No automated live test has been run. Python automation and the new templates have **not** been
live-tested against QuickHR. The Selenium adapter was exercised end-to-end only against a local
synthetic page (`tests/fixtures/quickhr_mock_*.html`). Locators marked `UNVERIFIED` in
`roster_importer/selectors.py` (OTP field/submit, login error, dropdown option and selected-value
classes, popup error area) and these behaviours need a read-only validation first:

- the rendered dropdown option text (the page records labels it sees; override a label only after review);
- reading In/Out Time, Break and Supervisor by accessible name;
- closing the popup without saving (Cancel/Close, then Escape, then a page reload);
- saving a second shift on an occupied cell (falls back to `NEEDS_MANUAL_ADD`);
- employee picker behaviour with long/virtualised lists and discovery completeness;
- the popup heading format `Name Schedule for Wed, 09 Dec`.

Shifts are done in Month View (checked read-only on 9 Dec 2026). It lists everyone and loads the staff rows
once per month instead of once per week. Week View leaves people out in some weeks (the week of 28 Dec 2026 –
3 Jan 2027 lists only staff still employed in January). A Test run on 28, 30 and 31 Dec found and checked those
people in Month View. (`month_view_first = False` in the browser adapter goes back to Week View, switching to
Month View only when someone is missing.)

Shifts are done one person at a time, A to Z, each person's shifts by date. While it runs, the page shows
"Now: Name (ID) · date · shift (person 12 of 81)". If a run ends early, the summary says **Stopped at** with
the name and date it had reached. Run the same file again to carry on; shifts already in QuickHR are skipped.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "QUICKHR_ALLOW_LIVE must be a TOML boolean" | Remove the quotes: `QUICKHR_ALLOW_LIVE = false` |
| Credentials "missing" after editing Cloud secrets | Save, then reboot the app |
| Chrome does not start locally | Update Google Chrome; Selenium Manager fetches the matching driver (needs internet once) |
| "No browser on this server" on the website | `packages.txt` must list `chromium` and `chromium-driver` (names only); reboot the app after deploy |
| `packages.txt` | Package names only, one per line, no comments (Cloud passes every word to apt-get) |
| "Approval is stale" | Inputs or selection changed after freezing; review and freeze again |
| `UNKNOWN` result | Check that cell in QuickHR, then start a new run: the item is reconciled first |
| "Switching QuickHR to Month View" | Normal at the start of every run, once the first week has loaded: Month View lists everyone. It loads every row once (about 1½–2 min), then carries on |
| "Not in the Employee Map, so skipped" | When the roster has an Employee Map sheet, only names in the map are used (team rule). Names not in it are never matched by guesswork; their shifts are listed to do by hand and nobody else's shifts are held back. Add them to the map to include them |
| Many half-day shifts skipped with "UNRESOLVED_SAME_DATE" | A name on that date matches nobody in QuickHR, so every half shift that day is held back (the name might be one of those people). Fix the name in the Employee Map, or, if the person is not in QuickHR yet, give them the ID **NOT IN QUICKHR** (also accepted: NONE, NEW, N/A, -). Their own shifts are then listed to do by hand and nobody else is held back |
| "Showing only the N staff in this run (employee filter)" | Normal: the page's employee filter is set to the people in this run, so QuickHR loads far fewer rows. A whole month of all ~180 staff needs about 1.7 GB in Chrome, which crashed the website version. If the filter can't be set, the run carries on with every row |
| "showing a week although Month View is selected; switching views again" | QuickHR finished a slow week load on top of Month View; the importer switches to Week View and back. Nothing to do |
| Summary box at the end of a run | Shown for Test runs and real runs: counts per result, how long it took, what was saved (nothing in a Test run) and what to look at next |
| "is not on the QuickHR schedule for Dec 2026" | Not listed in Month View either. Check that person's employment/schedule setup in QuickHR, or add those shifts by hand |
| Test run feels slow at the start | Normal: QuickHR shows about 20 staff rows at a time, so the month is scrolled to the bottom once (about 1½–2 min) before any shift is checked |
| "… Chrome stays open 20 seconds so you can look" | Says why: some shifts failed (see ❌ in the results), the run was stopped, or an unexpected error (the log names the stage and code line; the full traceback is in the Terminal window). Partial results and the report are kept either way. The last log line before it is a "Summary: …" of every status |
| Closing the Chrome window | Stops the run; every shift not yet done is marked "Not done (stopped)" |

## Code map

`QuickHR/roster_importer/`: `parser` (workbook), `identity` (directory/aliases), `rules` and
`templates` (allowlist), `planner`, `approval`, `journal`, `cells` (pure DOM decisions), `runner`
(jobs, lock, safety checks), `selectors` + `browser` (Selenium), `export`, `config`, `synthetic`
(test/sample workbooks). Synthetic samples: `roster_importer/samples/` (regenerate with
`python -m QuickHR.roster_importer.samples.make_samples`).

Tests: `.venv/bin/python -m pytest tests/test_quickhr_*.py`. The mock-browser test skips itself
when Chrome cannot start.
