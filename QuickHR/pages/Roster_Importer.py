"""Simple QuickHR roster importer: upload the roster, press one button, watch Chrome do it."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from datetime import date

import pandas as pd
import streamlit as st

from QuickHR.roster_importer import local_store
from QuickHR.roster_importer import selectors as S
from QuickHR.roster_importer.approval import freeze, inputs_digest, workbook_digest
from access_control import login_required
from QuickHR.roster_importer.browser import chromium_paths, has_display
from QuickHR.roster_importer.config import load_config
from QuickHR.roster_importer.export import to_xlsx
from QuickHR.roster_importer.identity import (
    Alias, PreviewResolver, Resolver, load_directory_csv, read_workbook_map,
)
from QuickHR.roster_importer.journal import JOURNAL_DIR, Journal
from QuickHR.roster_importer.parser import default_sheet, list_sheets, parse_workbook, year_from_sheet_name
from QuickHR.roster_importer.planner import BLOCKED, build_plan
from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES, rule_for
from QuickHR.roster_importer.runner import (
    MODE_APPLY, MODE_VALIDATE, Progress, RunRejected, RunRequest, Runner, run_discovery,
)

P = "rrs."  # session-state prefix for this page
LOCAL = has_display()  # a Mac with a screen: Chrome opens in a window you can see
WEB = not LOCAL  # Streamlit Cloud: Chrome runs hidden on the server, shown here as a live picture
RUN_HERE = LOCAL or chromium_paths()[0] is not None  # a browser is available to run QuickHR
FRIENDLY = {
    "ASSIGNED_VERIFIED": "✅ Added", "SKIPPED_EXISTING": "☑️ Already there", "READY": "✅ Checked (not saved)",
    "CONFLICT": "⚠️ Something else is already there", "NEEDS_MANUAL_ADD": "✋ Add by hand", "FAILED": "❌ Not added",
    "UNKNOWN": "❓ Check in QuickHR", "CANCELLED": "⏹ Not done (stopped)",
}

st.markdown(
    "<style>"
    ".rrs-hero {border-left: 6px solid #7d9b6a; background: rgba(125,155,106,0.10); padding: 1rem 1.3rem;"
    " border-radius: 0.6rem; margin-bottom: 1rem;}"
    ".rrs-hero h1 {font-size: 1.9rem; margin: 0;}"
    ".rrs-step {font-weight: 700; font-size: 1.2rem; color: #5f7d4e; margin: 1.3rem 0 0.4rem;}"
    "</style>"
    '<div class="rrs-hero"><h1>QuickHR Roster Importer</h1>'
    "<p>1. Upload the roster &nbsp;·&nbsp; 2. Test run (checks everything, saves nothing) &nbsp;·&nbsp; 3. Press the green "
    "button. You can watch Chrome add every shift.</p></div>",
    unsafe_allow_html=True,
)


def ss(name, default=None):
    return st.session_state.setdefault(P + name, default)


def put(name, value):
    st.session_state[P + name] = value


def step(text: str) -> None:
    st.markdown(f'<div class="rrs-step">{text}</div>', unsafe_allow_html=True)


def job_active() -> bool:
    job = ss("job")
    return bool(job and job["thread"].is_alive())


config = load_config()
company_id = config.company_id
if not RUN_HERE:
    st.warning("This server has no browser installed, so it can't run QuickHR. Check that `packages.txt` lists "
               "`chromium` and `chromium-driver`, or use **Start QuickHR** on your Mac.")
elif not config.has_credentials and WEB:
    st.error("Your QuickHR login is not set up on the website. In Streamlit: **Manage app → Settings → Secrets**, "
             "add QUICKHR_EMAIL and QUICKHR_PASSWORD, save, then reboot the app.")
elif not config.has_credentials:
    st.error("Your QuickHR login is not set up. Close this page, then double-click **Change QuickHR login** "
             "in the AMS_Streamlit folder (or start again with **Start QuickHR**).")
elif WEB:
    st.info("On the website, Chrome runs on Streamlit's server. A live picture of it appears below while it works. "
            "Keep this tab open until it finishes.")
for problem in config.problems:
    st.warning(problem)

session_id = ss("session_id", uuid.uuid4().hex)
journal: Journal = ss("journal") or Journal(company_id or "unset", JOURNAL_DIR / f"simple-{session_id}.json")
put("journal", journal)


def site_factory():
    from QuickHR.roster_importer.browser import SeleniumQuickHRSite

    # Visible window on a Mac; hidden on the website, with a live picture on this page.
    return SeleniumQuickHRSite(company_id=company_id, headless=WEB)


# --- 1. Roster ---------------------------------------------------------------------------------------
step("① Upload the roster")
upload = st.file_uploader("Roster workbook (.xlsx)", type=["xlsx"], label_visibility="collapsed")
if upload is not None and workbook_digest(upload.getvalue()) != ss("wb_sha"):
    put("wb_bytes", upload.getvalue())
    put("wb_sha", workbook_digest(upload.getvalue()))
    put("parsed", None)
wb_bytes = ss("wb_bytes")
if not wb_bytes:
    st.stop()

names = list_sheets(wb_bytes)
sheet = default_sheet(names)
if sheet is None:
    sheet = st.selectbox("Which sheet is the roster?", names, index=None)
    if sheet is None:
        st.stop()
year = year_from_sheet_name(sheet)
if year is None:
    year = st.number_input("Which year is this roster for?", min_value=2024, max_value=2100, value=None, step=1)
    if not year:
        st.stop()
parsed = ss("parsed")
if parsed is None or parsed.sheet_name != sheet or parsed.year != int(year):
    parsed = parse_workbook(wb_bytes, sheet, int(year))
    put("parsed", parsed)
if not parsed.dates:
    st.error("Couldn't find the dates in row 1 of this sheet. Use the advanced page to see why.")
    st.stop()
st.caption(f"Sheet **{sheet}** · {parsed.dates[0]:%d %b} – {parsed.dates[-1]:%d %b %Y} · {len(parsed.slots)} names found")

# --- 2. Staff list -------------------------------------------------------------------------------------
directory = ss("directory") or (local_store.load_staff() if LOCAL else None)
aliases: list[Alias] = ss("aliases") if ss("aliases") is not None else (local_store.load_aliases() if LOCAL else [])
put("directory", directory)
put("aliases", aliases)
workbook_map = read_workbook_map(wb_bytes)  # an "Employee Map" sheet in the roster: name -> employee ID
saved_names = {a.source_name.casefold() for a in aliases}
all_aliases = [*aliases, *(a for a in workbook_map if a.source_name.casefold() not in saved_names)]

# Team rule: when the roster has an Employee Map, only mapped names are used; nobody is matched by name guessing.
resolver = Resolver(directory, all_aliases, map_only=bool(workbook_map))
plan = build_plan(parsed, resolver, DEFAULT_DATE_RULES, {}, company_id or "unset")
unresolved_names = sorted({r.names[0] for r in plan.review if r.category in ("UNRESOLVED", "AMBIGUOUS", "INVALID_ALIAS")})

step("② Staff IDs" + (" ✓" if not unresolved_names else ""))
if workbook_map:
    st.caption(f"Using the **Employee Map** sheet in your roster for {len(workbook_map)} people "
               "(found in QuickHR by their ID). Only names in the map are used.")
not_mapped = sorted({r.names[0] for r in plan.review if r.category == "NOT_MAPPED"})
if not_mapped:
    st.warning(f"**Not in the Employee Map, so skipped ({len(not_mapped)}):** {', '.join(not_mapped)}. "
               "Add them to the map to include their shifts, otherwise add those shifts by hand. "
               "Everyone else's shifts go ahead as normal.")
not_in_quickhr = sorted({r.names[0] for r in plan.review if r.category == "NOT_IN_QUICKHR"})
if not_in_quickhr:
    st.caption(f"Marked **not in QuickHR** in the Employee Map: {', '.join(not_in_quickhr)}. Their shifts are listed "
               "to do by hand and don't hold back anyone else's.")
if unresolved_names and not workbook_map:
    st.caption("Someone isn't in QuickHR yet? Put their name in the Employee Map with **NOT IN QUICKHR** as the ID. "
               "Otherwise every half-day shift on the dates they work is held back, in case the name is someone else.")
c1, c2 = st.columns([1, 1]) if unresolved_names or not workbook_map else (st.expander("Staff list (optional)"), st.container())
with c1:
    can_browse = RUN_HERE and config.has_credentials and bool(company_id) and not job_active()
    if st.button("Load staff list from QuickHR" if not directory else "Reload staff list from QuickHR",
                 disabled=not can_browse, help="Chrome opens, logs in and reads the staff list. Nothing is changed."):
        progress, stop, otp, holder = Progress(), threading.Event(), queue.Queue(), {}

        def discover() -> None:
            holder["directory"] = run_discovery(site_factory, config.email, config.password, company_id, progress, otp)

        thread = threading.Thread(target=discover, daemon=True, name="quickhr-staff")
        thread.start()
        put("job", {"thread": thread, "progress": progress, "stop": stop, "otp": otp, "mode": "STAFF", "holder": holder,
                    "finalised": False})
    if directory:
        st.caption(f"{len(directory.employees)} staff ({directory.source})")
with c2:
    with st.expander("…or upload a staff list CSV (Staff ID, Full Name)"):
        csv_upload = st.file_uploader("Staff list CSV", type=["csv"], label_visibility="collapsed")
        if csv_upload is not None and csv_upload.file_id != ss("csv_id"):
            try:
                directory = load_directory_csv(csv_upload.getvalue(), csv_upload.name)
                put("directory", directory)
                put("csv_id", csv_upload.file_id)
                if LOCAL:
                    local_store.save_staff(directory)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

if directory and unresolved_names:
    st.markdown(f"**{len(unresolved_names)} name(s) in the roster don't match QuickHR exactly.** "
                "Pick the right person for each (leave blank to skip them). This is remembered next time.")
    choices = [f"{e.name} ({e.staff_id})" for e in sorted(directory.employees, key=lambda e: e.name.casefold())]
    by_label = {f"{e.name} ({e.staff_id})": e for e in directory.employees}
    fix_df = pd.DataFrame({"Name in roster": unresolved_names, "QuickHR person": [None] * len(unresolved_names)})
    edited = st.data_editor(
        fix_df, hide_index=True, width="stretch", key=P + f"fix_{len(aliases)}",
        disabled=["Name in roster"],
        column_config={"QuickHR person": st.column_config.SelectboxColumn(options=choices, width="large")},
    )
    picked = [(r["Name in roster"], r["QuickHR person"]) for _, r in edited.iterrows() if r["QuickHR person"]]
    if picked and st.button("Save these matches"):
        new = [*aliases, *(Alias(name, by_label[label].staff_id, by_label[label].name) for name, label in picked)]
        put("aliases", new)
        if LOCAL:
            local_store.save_aliases(new)
        st.rerun()
elif unresolved_names:
    st.info(f"{len(unresolved_names)} name(s) have no QuickHR ID yet. **Test run** below looks them up in QuickHR "
            "for you (nothing is changed). You can also load the staff list now, or add an 'Employee Map' sheet "
            "with name and employee_id to the roster.")

# --- 3. Check and go -------------------------------------------------------------------------------------
step("③ Put the shifts into QuickHR")
days = st.multiselect("Only these days (leave empty for all days)", parsed.dates, format_func=lambda d: f"{d:%a %d %b}")
write_set = [a for a in plan.ready if not days or a.day in days]
# Without a staff list, names with no ID are not "skipped" yet: Test run looks them up first.
lookup_needed = directory is None and any(r.category == "UNRESOLVED" for r in plan.review)
pending = []
if lookup_needed:
    preview = build_plan(parsed, PreviewResolver(None, all_aliases), DEFAULT_DATE_RULES, {}, company_id or "unset")
    pending = [a for a in preview.ready if a.staff_id.startswith("?") and (not days or a.day in days)]
attention = [a for a in plan.assignments if a.status == BLOCKED and (not days or a.day in days)]
skipped_names = [r for r in plan.review if r.category != "CONFLICT" and (not days or r.day in days)
                 and not (lookup_needed and r.category == "UNRESOLVED")]
manual = [a for a in write_set if a.manual_adjustment]

m1, m2, m3 = st.columns(3)
m1.metric("Shifts to add", len(write_set))
m2.metric("Skipped – do by hand", len(attention) + len(skipped_names))
m3.metric("Need time changes after", len(manual))
if pending:
    st.info(f"{len(pending)} more shift(s) are for people without a QuickHR ID yet. **Test run** first reads the "
            "staff list from QuickHR to match them by exact name, then checks every shift. Nothing is saved.")
st.caption("If a day already has a shift (often a placeholder), the new shift is added next to it. "
           "If the same shift is already there, it is skipped, so you can run the same file again "
           "(e.g. after adding names to the Employee Map) and only what's missing is added. "
           "Nothing in QuickHR is edited or deleted.")
if manual:
    st.caption("17–18 Dec get the normal templates; change their times in QuickHR afterwards (listed in the report).")


def shift_row(a) -> dict:
    return {"Date": f"{a.day:%a %d %b}", "Name": a.matched_name,
            "ID": "not matched yet" if a.staff_id.startswith("?") else a.staff_id,
            "Shift": a.template_name, "Time": f"{a.start}–{a.end}",
            "Note": "change times after" if a.manual_adjustment else ""}


def why_skipped(r) -> str:
    if r.category == "MANUAL_ONLY":
        return "rehearsal day – do by hand"
    return "name not found in QuickHR's staff list" if directory else "name not matched to QuickHR"


all_shifts = sorted([*write_set, *pending], key=lambda a: (a.day, a.matched_name.casefold(), a.start))
skip_rows = [{"Date": f"{a.day:%a %d %b}", "Name": a.matched_name, "Why": a.reason} for a in attention]
skip_rows += [{"Date": f"{r.day:%a %d %b}", "Name": r.names[0], "Why": why_skipped(r)} for r in skipped_names]
with st.expander(f"See the {len(all_shifts)} shifts"):
    st.dataframe(pd.DataFrame([shift_row(a) for a in all_shifts]), hide_index=True, width="stretch")
if skip_rows:
    with st.expander(f"See what's skipped ({len(skip_rows)})"):
        st.dataframe(pd.DataFrame(skip_rows), hide_index=True, width="stretch")
st.download_button("Download the roster check (Excel) – read from the file only, QuickHR not opened",
                   to_xlsx({"Shifts": pd.DataFrame([shift_row(a) for a in all_shifts]),
                            "Skipped": pd.DataFrame(skip_rows)}),
                   f"quickhr_roster_check_{date.today():%Y%m%d}.xlsx",
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", disabled=not all_shifts)

blockers = []
if not RUN_HERE:
    blockers.append("no browser on this server")
elif not config.has_credentials:
    blockers.append("set up your QuickHR login")
if WEB and not login_required():
    blockers.append("the website needs its APP_PASSWORD sign-in switched on")
if not config.allow_live:
    blockers.append("writing is switched off (QUICKHR_ALLOW_LIVE = false)")
if not write_set:
    blockers.append("no shifts to add")

if st.session_state.pop(P + "reset_confirm", False):
    st.session_state.pop(P + "confirm", None)
confirm = st.checkbox(f"Yes, add these {len(write_set)} shifts to {S.COMPANY_NAME}", key=P + "confirm",
                      disabled=bool(blockers) or job_active())


def start(mode: str) -> None:
    digest = inputs_digest(ss("wb_sha"), sheet, int(year), directory, all_aliases, DEFAULT_DATE_RULES, {}, company_id,
                           [a.key for a in write_set])
    approval = freeze(digest, company_id, [a.key for a in write_set],
                      sorted({a.day.isoformat() for a in write_set if rule_for(a.day, DEFAULT_DATE_RULES).kind.value != "STANDARD"}))
    cell_plan: dict = {}
    for a in plan.ready:
        cell_plan.setdefault((a.staff_id, a.day), []).append(a)
    progress, stop, otp = Progress(), threading.Event(), queue.Queue()
    request = RunRequest(mode=mode, items=list(write_set), company_id=company_id, email=config.email,
                         password=config.password, allow_live=config.allow_live, approval=approval,
                         approval_digest_now=digest, cell_plan=cell_plan, add_anyway=True)
    try:
        runner = Runner(site_factory, request, journal, progress, stop, otp)
    except RunRejected as exc:
        st.error(str(exc))
        return
    thread = threading.Thread(target=runner.run, daemon=True, name=f"quickhr-{mode.lower()}")
    thread.start()
    put("job", {"thread": thread, "progress": progress, "stop": stop, "otp": otp, "mode": mode, "finalised": False,
                "started": time.time()})


def start_test_with_lookup() -> None:
    """Read-only: read the staff list, match names exactly, then test-run every matched shift."""
    progress, stop, otp, holder = Progress(), threading.Event(), queue.Queue(), {}
    chosen = set(days)

    def work() -> None:
        found = run_discovery(site_factory, config.email, config.password, company_id, progress, otp)
        if found is None:
            return
        holder["directory"] = found
        looked_up = build_plan(parsed, Resolver(found, all_aliases), DEFAULT_DATE_RULES, {}, company_id)
        items = [a for a in looked_up.ready if not chosen or a.day in chosen]
        missing = len({r.names[0] for r in looked_up.review if r.category in ("UNRESOLVED", "AMBIGUOUS")})
        progress.note(f"Matched names: {len(items)} shift(s) to check; {missing} name(s) not found in QuickHR")
        if stop.is_set():
            progress.set(state="STOPPED", message="Stopped before checking shifts")
            return
        if not items:
            progress.set(state="ERROR", message="None of these roster names were found in QuickHR's staff list")
            return
        cell_plan: dict = {}
        for a in looked_up.ready:
            cell_plan.setdefault((a.staff_id, a.day), []).append(a)
        request = RunRequest(mode=MODE_VALIDATE, items=items, company_id=company_id, email=config.email,
                             password=config.password, allow_live=False, approval=None, approval_digest_now="",
                             cell_plan=cell_plan, add_anyway=True)
        try:
            Runner(site_factory, request, journal, progress, stop, otp).run()
        except RunRejected as exc:
            progress.set(state="ERROR", message=str(exc))

    thread = threading.Thread(target=work, daemon=True, name="quickhr-test-lookup")
    thread.start()
    put("job", {"thread": thread, "progress": progress, "stop": stop, "otp": otp, "mode": MODE_VALIDATE,
                "holder": holder, "finalised": False, "started": time.time()})


SUMMARY_HELP = {
    "READY": "the add box opened with the right template, times and break, then closed without saving",
    "ASSIGNED_VERIFIED": "saved and seen in QuickHR afterwards",
    "SKIPPED_EXISTING": "the same shift was already in QuickHR, so nothing was added",
    "FAILED": "see Details in the table below",
    "CONFLICT": "another shift is in the way; check that cell in QuickHR",
    "NEEDS_MANUAL_ADD": "the + button wasn't available; add these by hand",
    "UNKNOWN": "Chrome couldn't confirm the save; check these in QuickHR",
    "CANCELLED": "the run ended before reaching these",
}


def run_summary(job: dict, results: dict) -> None:
    """One box at the end of every run (Test run or real run): what happened, how long it took, what's next."""
    snap = job["progress"].snapshot()
    test = job["mode"] == MODE_VALIDATE
    counts: dict[str, int] = {}
    for status, _ in results.values():
        counts[status] = counts.get(status, 0) + 1
    minutes = max(0, int(round((job.get("ended", time.time()) - job.get("started", time.time())) / 60)))
    ended = {"DONE": "finished", "STOPPED": "stopped early", "ERROR": "stopped with a problem"}.get(snap["state"],
                                                                                                    "ended")
    lines = [f"**{'Test run' if test else 'Adding shifts'} {ended}** after about {minutes} min — "
             f"{len(results)} shift(s) in this run."]
    lines += [f"- {FRIENDLY.get(status, status)}: **{counts[status]}** — {SUMMARY_HELP.get(status, '')}"
              for status in FRIENDLY if counts.get(status)]
    lines.append("- **Nothing was saved to QuickHR** (Test run)." if test else
                 f"- **Saved to QuickHR: {counts.get('ASSIGNED_VERIFIED', 0)}**.")
    by_hand = len(attention) + len(skipped_names)
    if by_hand:
        lines.append(f"- Not in this run: **{by_hand}** shift(s) to do by hand (see “Do by hand” in the report).")
    if snap["message"] and snap["state"] in ("ERROR", "STOPPED"):
        lines.append(f"- Why it stopped: {snap['message']}")
    if snap.get("stopped_at"):
        lines.append(f"- Stopped at: **{snap['stopped_at']}**. That shift and the ones after it were not done. "
                     "Run the same file again to carry on; shifts already in QuickHR are skipped.")
    problems = sum(counts.get(s, 0) for s in ("FAILED", "CONFLICT", "NEEDS_MANUAL_ADD", "UNKNOWN", "CANCELLED"))
    if problems:
        lines.append("\nNext: look at the rows that aren't ✅/☑️ in the table below, or download the report.")
        st.warning("\n".join(lines))
    else:
        lines.append("\nEverything in this run worked." + (" You can do the real run for these days." if test else ""))
        st.success("\n".join(lines))


b1, b2 = st.columns([2, 1])
if b1.button(f"▶  Add {len(write_set)} shifts to QuickHR", type="primary", width="stretch",
             disabled=bool(blockers) or not confirm or job_active()):
    put("reset_confirm", True)
    start(MODE_APPLY)
can_test = RUN_HERE and config.has_credentials and bool(company_id) and bool(write_set or pending)
if b2.button("Test run (opens each shift, saves nothing)", width="stretch", disabled=not can_test or job_active()):
    if pending:
        start_test_with_lookup()
    else:
        start(MODE_VALIDATE)
if len({a.day for a in [*write_set, *pending]}) > 2:
    st.caption("Tip: a test run of the whole roster opens every shift and can take a long time. "
               "Pick one or two days above for a quick check.")
if blockers:
    st.caption("Can't add yet: " + "; ".join(blockers) + ".")


# --- Progress and results ----------------------------------------------------------------------------------
def problem_state(snap: dict) -> bool:
    return snap["state"] in ("ERROR", "STOPPED") or any(s in ("FAILED", "UNKNOWN") for s, _ in snap["results"].values())


def panel() -> None:
    job = ss("job")
    if not job:
        return
    snap = job["progress"].snapshot()
    alive = job["thread"].is_alive()
    title = {"APPLY": "Adding shifts", "VALIDATE": "Test run", "STAFF": "Loading staff list"}[job["mode"]]
    with st.container(border=True):
        state = {"STARTING": "starting Chrome…", "AWAITING_OTP": "waiting for your verification code",
                 "RUNNING": "working…", "DONE": "finished", "STOPPED": "stopped", "ERROR": "stopped with a problem"}
        st.markdown(f"**{title}** — {state.get(snap['state'], snap['state'])}")
        if snap["message"] and snap["state"] in ("ERROR", "STOPPED", "AWAITING_OTP"):
            st.warning(snap["message"])
        if snap["total"]:
            st.progress(min(snap["done"] / snap["total"], 1.0), text=f"{snap['done']} of {snap['total']}")
        if snap["current"] and alive:
            st.caption(f"Now: {snap['current']}")
        if WEB and snap["frame"] and (alive or problem_state(snap)):
            st.image(snap["frame"], caption="Live view of Chrome on the server (not saved anywhere)", width="stretch")
        if alive and snap["state"] == "AWAITING_OTP":
            with st.form(P + "otp", clear_on_submit=True):
                code = st.text_input("Verification code (or type it straight into Chrome)", type="password")
                if st.form_submit_button("Send code") and code.strip():
                    job["otp"].put(code.strip())
        if alive and job["mode"] != "STAFF" and st.button("Stop after this shift"):
            job["stop"].set()
        problem = problem_state(snap)
        with st.expander("What Chrome is doing (send a screenshot of this if something goes wrong)", expanded=problem):
            st.code("\n".join(snap["log"][-40:]) or "—", language=None)
    if not alive and not job["finalised"]:
        job["finalised"] = True
        job["ended"] = time.time()
        found = job.get("holder", {}).get("directory")
        if found:
            put("directory", found)
            if LOCAL:
                local_store.save_staff(found)
        st.rerun(scope="app")


# The website's server is slow: refresh the progress panel less often there so the run gets the CPU.
st.fragment(run_every=(3.0 if WEB else 1.0) if job_active() else None)(panel)()

job = ss("job")
if job and job["mode"] in (MODE_APPLY, MODE_VALIDATE) and not job_active():
    results = job["progress"].snapshot()["results"]
    by_key = plan.by_key()
    rows = [{"Name": by_key[k].matched_name, "Date": f"{by_key[k].day:%a %d %b}", "Result": FRIENDLY.get(status, status),
             "Shift": by_key[k].template_name, "Time": f"{by_key[k].start}–{by_key[k].end}", "Details": note}
            for k, (status, note) in results.items() if k in by_key]
    if rows:
        frame = pd.DataFrame(rows)
        run_summary(job, results)
        st.dataframe(frame, hide_index=True, width="stretch")
        report = {"Results": frame,
                  "Change times after": pd.DataFrame([{"Date": a.day.isoformat(), "Name": a.matched_name, "ID": a.staff_id,
                                                        "Shift": a.template_name} for a in plan.ready if a.manual_adjustment]),
                  "Do by hand": pd.DataFrame([{"Date": a.day.isoformat(), "Name": a.matched_name, "Why": a.reason}
                                              for a in plan.assignments if a.status == BLOCKED]
                                             + [{"Date": r.day.isoformat(), "Name": r.names[0], "Why": r.reason}
                                                for r in plan.review if r.category != "CONFLICT"])}
        st.download_button("Download the report (Excel)", to_xlsx(report),
                           f"quickhr_roster_report_{date.today():%Y%m%d}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if any(s == "UNKNOWN" for s, _ in results.values()):
            st.info("❓ means Chrome couldn't confirm that one. Press the green button again: it checks QuickHR "
                    "for that shift first and never adds the same shift twice.")

st.caption("Need filters, name aliases or date rules? Use **Roster Importer (advanced)** in the sidebar.")
