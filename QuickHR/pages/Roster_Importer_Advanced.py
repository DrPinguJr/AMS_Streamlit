"""QuickHR roster importer: workbook -> reviewed plan -> read-only validation -> approved live apply."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from access_control import login_required
from QuickHR.roster_importer import selectors as S
from QuickHR.roster_importer.approval import approval_valid, freeze, inputs_digest, workbook_digest
from QuickHR.roster_importer.browser import chromium_paths, has_display
from QuickHR.roster_importer.config import load_config
from QuickHR.roster_importer.export import to_csv, to_xlsx
from QuickHR.roster_importer.identity import (
    Alias, Directory, Resolver, aliases_to_csv, load_aliases_csv, load_directory_csv,
)
from QuickHR.roster_importer.journal import ALL_STATUSES, JOURNAL_DIR, Journal
from QuickHR.roster_importer.parser import default_sheet, list_sheets, parse_workbook, year_from_sheet_name
from QuickHR.roster_importer.planner import BLOCKED, READY, build_plan, week_start
from QuickHR.roster_importer.rules import DEFAULT_DATE_RULES, PROVISIONAL_KINDS, rule_for, rules_from_json, rules_to_json
from QuickHR.roster_importer.runner import (
    MODE_APPLY, MODE_VALIDATE, Progress, RunRejected, RunRequest, Runner, preview, run_discovery,
)
from QuickHR.roster_importer.templates import NOT_MAPPED, TEMPLATES, label_for

P = "rri."  # session-state prefix; everything here is per browser session
CSS = """
<style>
.rri-hero {border-left: 6px solid #7d9b6a; background: rgba(125,155,106,0.10); padding: 1rem 1.3rem;
           border-radius: 0.6rem; margin-bottom: 1rem;}
.rri-hero h1 {font-size: 1.9rem; margin: 0; color: inherit;}
.rri-hero p {margin: 0.3rem 0 0; opacity: 0.8;}
.rri-step {font-weight: 700; font-size: 1.15rem; color: #5f7d4e; border-bottom: 1px solid rgba(125,155,106,0.35);
           padding-bottom: 0.25rem; margin: 1.4rem 0 0.6rem;}
.rri-note {border-left: 4px solid #c08a8f; background: rgba(192,138,143,0.10); padding: 0.55rem 0.9rem;
           border-radius: 0.4rem; margin: 0.4rem 0;}
</style>
"""


def ss(name: str, default=None):
    return st.session_state.setdefault(P + name, default)


def put(name: str, value) -> None:
    st.session_state[P + name] = value


def step(title: str) -> None:
    st.markdown(f'<div class="rri-step">{title}</div>', unsafe_allow_html=True)


def note(text: str) -> None:
    st.markdown(f'<div class="rri-note">{text}</div>', unsafe_allow_html=True)


def cleanup_old_journals(max_age_hours: int = 24) -> None:
    if not JOURNAL_DIR.exists():
        return
    cutoff = time.time() - max_age_hours * 3600
    for path in JOURNAL_DIR.glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def is_local_request() -> bool:
    try:
        host = (st.context.headers.get("Host") or "").split(":")[0]
    except Exception:  # noqa: BLE001
        return False
    return host in ("localhost", "127.0.0.1", "::1")


def job_active() -> bool:
    job = ss("job")
    return bool(job and job["thread"].is_alive())


def clear_session() -> None:
    job = ss("job")
    if job:
        job["stop"].set()
    journal = ss("journal")
    if journal is not None:
        journal.delete_file()
    for name in [k for k in st.session_state if str(k).startswith(P)]:
        del st.session_state[name]


# --------------------------------------------------------------------------------------------------
st.markdown(CSS, unsafe_allow_html=True)
st.markdown(
    '<div class="rri-hero"><h1>Roster Importer · Advanced</h1>'
    "<p>Turn the GBTB roster workbook into QuickHR schedule assignments. Preview offline, validate read-only, "
    "then apply an approved selection. Nothing is written unless you freeze an approval and press Apply.</p></div>",
    unsafe_allow_html=True,
)
cleanup_old_journals()
config = load_config()
RUN_HERE = has_display() or chromium_paths()[0] is not None  # Mac window, or hidden Chromium on the server
session_id = ss("session_id", uuid.uuid4().hex)
company_id = config.company_id

with st.expander("Configuration check (redacted)", expanded=bool(config.problems)):
    st.dataframe(pd.DataFrame(config.redacted()), hide_index=True, width="stretch")
    for problem in config.problems:
        st.warning(problem)
    st.caption(
        "Secrets go in `.streamlit/secrets.toml` locally, or the app's Settings → Secrets on Streamlit Community "
        "Cloud. See `QuickHR/README.md`. Passwords are never shown here."
    )
    if st.button("Browser diagnostics", icon=":material/troubleshoot:"):
        from QuickHR.roster_importer.browser import environment_diagnostics

        st.json(environment_diagnostics())
    unverified = S.unverified()
    st.caption(f"{len(unverified)} QuickHR locators are not yet verified live: "
               + ", ".join(name for name, _, _ in unverified))

if not company_id:
    st.error("QUICKHR_COMPANY_ID is invalid; only the offline preview is meaningful until it is fixed.")

journal: Journal = ss("journal") or Journal(company_id or "unset", JOURNAL_DIR / f"{session_id}.json")
put("journal", journal)

# --- 1. Workbook ----------------------------------------------------------------------------------
step("1 · Workbook")
upload = st.file_uploader("Roster workbook (.xlsx)", type=["xlsx"], help="Read in memory only; the file is never modified.")
if upload is not None:
    data = upload.getvalue()
    sha = workbook_digest(data)
    if sha != ss("wb_sha"):
        for name in ("selected", "approval", "preview", "editor_version", "parsed"):
            st.session_state.pop(P + name, None)
        put("wb_bytes", data)
        put("wb_sha", sha)
        put("wb_name", upload.name)

wb_bytes: bytes | None = ss("wb_bytes")
if not wb_bytes:
    st.info("Upload the roster workbook to begin. Synthetic sample: `QuickHR/roster_importer/samples/synthetic_roster.xlsx`.")
    st.stop()

try:
    sheet_names = list_sheets(wb_bytes)
except Exception as exc:  # noqa: BLE001
    st.error(f"Could not open the workbook: {type(exc).__name__}")
    st.stop()

default = default_sheet(sheet_names)
c1, c2, c3 = st.columns([2, 1, 1])
sheet = c1.selectbox(
    "Roster worksheet",
    sheet_names,
    index=sheet_names.index(default) if default in sheet_names else None,
    placeholder="Choose the master roster sheet",
    help="Only this sheet is imported. My Shifts, Special Days, weekly tabs and Shift List repeat the same people.",
)
if sheet is None:
    st.warning("No worksheet named 'Roster Dec 2026' (or a 'Roster…' second tab). Choose the master roster sheet.")
    st.stop()
sheet_year = year_from_sheet_name(sheet)
if sheet_year:
    c2.text_input("Year", value=str(sheet_year), disabled=True, help="Taken from the sheet name.")
    year = sheet_year
else:
    year = c2.number_input("Year (not in sheet name)", min_value=2024, max_value=2100, value=None, step=1)
    if not year:
        st.warning("Enter the roster year; it is never guessed from today's date.")
        st.stop()
c3.selectbox("Calendar view", ["Week View"], disabled=True, help="Month View is reserved until its page structure is verified.")

parse_key = (ss("wb_sha"), sheet, int(year))
parsed = (ss("parsed") or {}).get(parse_key)
if parsed is None:
    try:
        parsed = parse_workbook(wb_bytes, sheet, int(year))
    except Exception as exc:  # noqa: BLE001
        st.error(f"Could not parse {sheet!r}: {type(exc).__name__}: {str(exc)[:200]}")
        st.stop()
    put("parsed", {parse_key: parsed})

if not parsed.dates:
    st.error("No valid date columns found in row 1. Check the layout issues below.")
st.caption(
    f"**{ss('wb_name')}** · sheet **{parsed.sheet_name}** · detected range **{parsed.detected_range or '—'}** · "
    f"{len(parsed.dates)} dates" + (f" ({parsed.dates[0]:%a %d %b %Y} – {parsed.dates[-1]:%a %d %b %Y})" if parsed.dates else "")
)
layout = parsed.by_category("LAYOUT")
if layout:
    st.error(f"{len(layout)} layout problems: affected rows/columns are not imported.")
    st.dataframe(pd.DataFrame([vars(i) for i in layout]), hide_index=True, width="stretch")
for text in parsed.notes[:10]:
    st.caption(text)

# --- 2. Rules ---------------------------------------------------------------------------------------
rules = ss("rules", dict(DEFAULT_DATE_RULES))
label_overrides: dict[str, str] = ss("labels", {})
with st.expander("Date rules and template labels"):
    st.markdown("Exceptions are keyed by full ISO date, so they never repeat on another month's 16th–19th.")
    day_rows = [
        {"Date": d.isoformat(), "Day": f"{d:%a}", "Team": parsed.team_on_duty.get(d, ""), "Rule": rule_for(d, rules).kind.value,
         "Rule notes": " · ".join(rule_for(d, rules).notes), "Sheet notes (row 3)": parsed.day_notes.get(d, "")}
        for d in parsed.dates
    ]
    st.dataframe(pd.DataFrame(day_rows), hide_index=True, width="stretch")
    rules_text = st.text_area("Date rules (JSON)", value=rules_to_json(rules), height=220)
    if st.button("Apply date rules"):
        try:
            put("rules", rules_from_json(rules_text))
            st.rerun()
        except (ValueError, KeyError) as exc:
            st.error(f"Rules not applied: {exc}")
    st.markdown("**Template allowlist** — only these are ever selected. Times come from here, never from a label. "
                f"Not mapped: {', '.join(NOT_MAPPED)}.")
    template_df = pd.DataFrame(
        [{"Code": t.full_code, "Short": t.code, "Template": t.name, "Start": t.start, "End": t.end,
          "Dropdown label": label_for(t.code, label_overrides)} for t in TEMPLATES.values()]
    )
    edited_labels = st.data_editor(
        template_df, hide_index=True, width="stretch", disabled=["Code", "Short", "Template", "Start", "End"],
        key=P + "labels_editor",
    )
    st.caption("Change a dropdown label only after a read-only validation showed QuickHR renamed it (reviewed alias).")
    new_overrides = {row["Short"]: row["Dropdown label"] for _, row in edited_labels.iterrows()
                     if row["Dropdown label"].strip() and row["Dropdown label"].strip() != TEMPLATES[row["Short"]].default_label()}
    if new_overrides != label_overrides:
        put("labels", new_overrides)
        label_overrides = new_overrides

# --- 3. Identities ----------------------------------------------------------------------------------
step("2 · Employee identities")
directory: Directory | None = ss("directory")
aliases: list[Alias] = ss("aliases", [])
i1, i2 = st.columns(2)
with i1:
    dir_upload = st.file_uploader("Employee directory CSV (private)", type=["csv"],
                                  help="Columns like 'Staff ID' and 'Full Name'. IDs are kept as text.")
    if dir_upload is not None and dir_upload.file_id != ss("dir_file_id"):
        try:
            put("directory", load_directory_csv(dir_upload.getvalue(), dir_upload.name))
            put("dir_file_id", dir_upload.file_id)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    if directory:
        st.caption(f"{len(directory.employees)} employees from {directory.source}.")
        for problem in directory.problems[:10]:
            st.caption(f"⚠ {problem}")
with i2:
    alias_upload = st.file_uploader("Alias mapping CSV", type=["csv"], help="source_name, staff_id, quickhr_name")
    if alias_upload is not None and alias_upload.file_id != ss("alias_file_id"):
        try:
            put("aliases", load_aliases_csv(alias_upload.getvalue()))
            st.session_state.pop(P + "aliases_draft", None)
            put("alias_file_id", alias_upload.file_id)
            put("alias_version", ss("alias_version", 0) + 1)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    discover_disabled = not (config.has_credentials and company_id and RUN_HERE) or job_active()
    if st.button("Discover employees from QuickHR (read-only)", disabled=discover_disabled,
                 help="Logs in and reads the Schedule employee picker. Never opens an Add popup."):
        st.session_state[P + "discover_request"] = True

resolver = Resolver(directory, aliases)
plan = build_plan(parsed, resolver, rules, label_overrides, company_id or "unset")
unresolved = [r for r in plan.review if r.category in ("UNRESOLVED", "AMBIGUOUS", "INVALID_ALIAS")]

with st.expander(f"Alias mapping ({len(aliases)}) — operator-reviewed name → staff ID", expanded=bool(unresolved and directory)):
    st.caption("Use an alias for spelling differences or homonyms. Suggestions are hints only; an ID is never guessed.")
    if unresolved and st.button("Add unresolved names to the table"):
        known = {a.source_name for a in aliases}
        extra = [Alias(name, "", "") for r in unresolved for name in r.names if name not in known]
        put("aliases_draft", [*aliases, *{a.source_name: a for a in extra}.values()])
        put("alias_version", ss("alias_version", 0) + 1)
        st.rerun()
    draft = ss("aliases_draft") or aliases
    alias_df = pd.DataFrame([vars(a) for a in draft], columns=["source_name", "staff_id", "quickhr_name"]).astype(str)
    edited_aliases = st.data_editor(
        alias_df, num_rows="dynamic", hide_index=True, width="stretch", key=f"{P}alias_editor_{ss('alias_version', 0)}",
        column_config={"source_name": "Name in workbook (exact)", "staff_id": st.column_config.TextColumn("QuickHR staff ID"),
                       "quickhr_name": "QuickHR full name (optional with directory)"},
    )
    new_aliases = [Alias(str(r.source_name), str(r.staff_id).strip(), str(r.quickhr_name).strip())
                   for r in edited_aliases.fillna("").itertuples() if str(r.source_name).strip() and str(r.staff_id).strip()]
    if new_aliases != aliases:
        put("aliases", new_aliases)
        st.rerun()
    for name_key, problem in resolver.alias_problems.items():
        st.warning(f"Alias '{name_key}': {problem}")
    st.download_button("Download alias mapping CSV", aliases_to_csv(aliases), "quickhr_aliases.csv", "text/csv",
                       disabled=not aliases)

if unresolved:
    st.warning(f"{len(unresolved)} source slots have no confirmed identity. They are not planned.")
    st.dataframe(
        pd.DataFrame([{"Date": r.day.isoformat(), "Name in workbook": r.names[0], "Cell": ", ".join(r.source_cells),
                       "Station": ", ".join(r.stations), "Status": r.category, "Reason": r.reason,
                       "Suggestions (not applied)": "; ".join(r.suggestions)} for r in unresolved]),
        hide_index=True, width="stretch",
    )

# --- 4. Totals --------------------------------------------------------------------------------------
step("3 · Review")
blocked = [a for a in plan.assignments if a.status == BLOCKED]
manual_only = [r for r in plan.review if r.category == "MANUAL_ONLY"]
quarantined = parsed.by_category("QUARANTINED")
excluded = parsed.by_category("EXCLUDED")
m = st.columns(6)
m[0].metric("Unique staff (names)", len({s.raw_name for s in parsed.slots}))
m[1].metric("Source slots", len(parsed.slots))
m[2].metric("Planned assignments", len(plan.ready))
m[3].metric("Manual adjustments", len(plan.manual_adjustments))
m[4].metric("Exclusions", len(excluded))
m[5].metric("Conflicts / review", len(blocked) + len(unresolved) + len(quarantined) + len(layout))
st.caption("One employee may have two assignments on a day (e.g. Floater 3 AM and PM are separate). "
           f"Manual-only rehearsal slots: {len(manual_only)}.")

with st.expander(f"Blocked for review ({len(blocked)}), manual-only ({len(manual_only)}), quarantined cells ({len(quarantined)})"):
    if blocked:
        st.markdown("**Blocked planned days** — fix in the workbook or handle manually in QuickHR")
        st.dataframe(pd.DataFrame([{"Date": a.day.isoformat(), "Name": a.matched_name, "Staff ID": a.staff_id,
                                    "Cells": ", ".join(a.source_cells), "Reason": a.reason} for a in blocked]),
                     hide_index=True, width="stretch")
    if manual_only:
        st.markdown("**Manual-only dates**")
        st.dataframe(pd.DataFrame([{"Date": r.day.isoformat(), "Name": r.names[0], "Cell": r.source_cells[0],
                                    "Station": r.stations[0], "Reason": r.reason} for r in manual_only]),
                     hide_index=True, width="stretch")
    if quarantined:
        st.markdown("**Quarantined cells** — never imported")
        st.dataframe(pd.DataFrame([vars(i) for i in quarantined]), hide_index=True, width="stretch")
    with st.popover(f"Excluded markers ({len(excluded)})"):
        st.dataframe(pd.DataFrame([vars(i) for i in excluded]), hide_index=True)

# --- 5. Review table and selection -------------------------------------------------------------------
results: dict[str, tuple[str, str]] = dict(ss("preview") or {})
for k, entry in journal.entries.items():
    results[k] = (entry.status, entry.note)
job = ss("job")
if job:
    results.update(job["progress"].snapshot()["results"])

selected: set[str] = ss("selected", set())
ready_keys = {a.key for a in plan.ready}
if selected - ready_keys:
    selected &= ready_keys
    put("selected", selected)

weeks = sorted({week_start(d) for d in parsed.dates})
f1, f2, f3, f4 = st.columns([1.2, 2, 2, 1.2])
week_choice = f1.selectbox("Week", ["All weeks", *weeks],
                           format_func=lambda w: w if isinstance(w, str) else f"{w:%d %b} – {w + timedelta(days=6):%d %b}")
date_choice = f2.multiselect("Dates", parsed.dates, format_func=lambda d: f"{d:%a %d %b}")
people = sorted({a.matched_name for a in plan.assignments})
people_choice = f3.multiselect("Employees", people)
status_choice = f4.selectbox("Status", ["All", READY, BLOCKED, "Flagged"])


def visible(a) -> bool:
    if not isinstance(week_choice, str) and week_start(a.day) != week_choice:
        return False
    if date_choice and a.day not in date_choice:
        return False
    if people_choice and a.matched_name not in people_choice:
        return False
    if status_choice in (READY, BLOCKED) and a.status != status_choice:
        return False
    return status_choice != "Flagged" or bool(a.flags)


shown = [a for a in plan.assignments if visible(a)]
b1, b2, b3, _ = st.columns([1.3, 1.3, 1.3, 3])
if b1.button("Select all READY shown", disabled=job_active()):
    selected |= {a.key for a in shown if a.status == READY}
    put("editor_version", ss("editor_version", 0) + 1)
if b2.button("Clear shown", disabled=job_active()):
    selected -= {a.key for a in shown}
    put("editor_version", ss("editor_version", 0) + 1)
if b3.button("Clear all", disabled=job_active()):
    selected.clear()
    put("editor_version", ss("editor_version", 0) + 1)


def row(a) -> dict:
    status, result_note = results.get(a.key, ("", ""))
    return {
        "Select": a.key in selected, "Date": a.day.isoformat(), "Day": f"{a.day:%a}",
        "Original name": " / ".join(a.source_names), "Matched name": a.matched_name, "Staff ID": a.staff_id,
        "Stations": ", ".join(a.stations), "Source cells": ", ".join(a.source_cells), "Role": a.role,
        "AM/PM": " + ".join(a.periods), "Template": a.template_code, "Dropdown label": a.label,
        "Start": a.start, "End": a.end, "Flags": " | ".join(a.flags), "Reason": a.reason, "Plan": a.status,
        "Result": status, "Result note": result_note, "key": a.key,
    }


filter_sig = hash((str(week_choice), tuple(date_choice), tuple(people_choice), status_choice, ss("editor_version", 0),
                   parse_key, len(plan.assignments)))
snapshot_name = f"table_{filter_sig}"
if ss("table_sig") != snapshot_name:
    put("table_sig", snapshot_name)
    put("table_df", pd.DataFrame([row(a) for a in shown], columns=list(row(plan.assignments[0]).keys()) if plan.assignments else ["Select", "key"]))
base_df: pd.DataFrame = ss("table_df")
# Refresh result columns without disturbing the selection edits.
if not base_df.empty:
    base_df = base_df.assign(**{
        "Result": [results.get(k, ("", ""))[0] for k in base_df["key"]],
        "Result note": [results.get(k, ("", ""))[1] for k in base_df["key"]],
    })
edited = st.data_editor(
    base_df, hide_index=True, width="stretch", height=420, key=f"{P}editor_{snapshot_name}",
    disabled=True if job_active() else [c for c in base_df.columns if c != "Select"],
    column_order=[c for c in base_df.columns if c != "key"],
    column_config={"Select": st.column_config.CheckboxColumn("Select", help="Only READY rows can be written"),
                   "Reason": st.column_config.TextColumn(width="large")},
)
if not edited.empty and not job_active():
    by_key = plan.by_key()
    for k, sel in zip(edited["key"], edited["Select"]):
        if sel and by_key[k].status == READY:
            selected.add(k)
        else:
            selected.discard(k)
put("selected", selected)

write_set = [a for a in plan.ready if a.key in selected]
hidden = [a for a in write_set if not visible(a)]
st.markdown(
    f"**Exact write set: {len(write_set)} assignment(s)** for {S.COMPANY_NAME} (`{company_id or 'unset'}`)"
    + (f" — {len(hidden)} of them are hidden by the current filters" if hidden else "")
)
if write_set:
    with st.expander("Show the exact write set"):
        st.dataframe(pd.DataFrame([{k: v for k, v in row(a).items() if k not in ("Select", "key")} for a in write_set]),
                     hide_index=True, width="stretch")
blocked_selected = [a for a in shown if a.status == BLOCKED and a.key in selected]
if blocked_selected:
    st.warning("Blocked rows cannot be selected.")

# --- 6. Actions ----------------------------------------------------------------------------------------
step("4 · Preview, validate, approve, apply")
digest_now = inputs_digest(ss("wb_sha"), sheet, int(year), directory, aliases, rules, label_overrides,
                           company_id or "unset", [a.key for a in write_set])
cell_plan: dict = {}
for a in plan.ready:
    cell_plan.setdefault((a.staff_id, a.day), []).append(a)
if not RUN_HERE:
    st.warning("No browser on this server. Use the simple Roster Importer page or **Start QuickHR** on your Mac.")


def site_factory():
    from QuickHR.roster_importer.browser import SeleniumQuickHRSite

    return SeleniumQuickHRSite(company_id=company_id, headless=not has_display())  # visible on a Mac


def start_run(mode: str) -> None:
    if job_active():
        st.error("A run is already active in this session.")
        return
    progress, stop, otp = Progress(), threading.Event(), queue.Queue()
    request = RunRequest(
        mode=mode, items=list(write_set), company_id=company_id, email=config.email, password=config.password,
        allow_live=config.allow_live, approval=ss("approval"), approval_digest_now=digest_now, cell_plan=cell_plan,
        add_anyway=bool(st.session_state.get(P + "add_anyway", True)),
    )
    try:
        runner = Runner(site_factory, request, journal, progress, stop, otp)
    except RunRejected as exc:
        st.error(f"Run not started: {exc}")
        return
    thread = threading.Thread(target=runner.run, name=f"quickhr-{mode.lower()}", daemon=True)
    thread.start()
    put("job", {"thread": thread, "progress": progress, "stop": stop, "otp": otp, "mode": mode, "finalised": False})


st.checkbox("Add even when a day already has shifts (placeholders); never edit or delete them", value=True,
            key=P + "add_anyway", help="Untick to skip days that already have a shift instead.")
a1, a2 = st.columns(2)
with a1:
    st.markdown("**Offline preview** — no browser, no credentials, zero writes.")
    if st.button("Preview selected", icon=":material/visibility:", disabled=not write_set):
        put("preview", preview(write_set))
        st.rerun()
with a2:
    st.markdown("**Read-only validation** — logs in, opens each Add popup, checks template and times, closes without saving.")
    can_browse = config.has_credentials and bool(company_id) and not job_active() and RUN_HERE
    if st.button("Validate selected in QuickHR", icon=":material/fact_check:", disabled=not (write_set and can_browse)):
        start_run(MODE_VALIDATE)
    if not config.has_credentials:
        st.caption("Needs QUICKHR_EMAIL and QUICKHR_PASSWORD in secrets.")

approval = ss("approval")
valid = approval_valid(approval, digest_now, company_id)
provisional = sorted({a.day.isoformat() for a in write_set if rule_for(a.day, rules).kind in PROVISIONAL_KINDS})
with st.container(border=True):
    st.markdown(f"**Approval** · company **{S.COMPANY_NAME}** (`{company_id or 'unset'}`) · **{len(write_set)}** selected")
    if approval and not valid:
        st.warning("The frozen approval is stale (workbook, mappings, rules, labels or selection changed). Freeze again.")
    elif valid:
        st.success(f"Approval frozen {approval.created_at}: {approval.count} assignments · digest {approval.digest[:12]}…")
    ack_selection = st.checkbox(f"I reviewed the exact write set of {len(write_set)} assignments", key=P + "ack_sel")
    ack_provisional = True
    if provisional:
        ack_provisional = st.checkbox(
            f"I acknowledge provisional dates {', '.join(provisional)} (manual time edits / launch rules) and will "
            "adjust times manually afterwards where flagged", key=P + "ack_prov")
    if st.button("Freeze approval", icon=":material/lock:",
                 disabled=not (write_set and ack_selection and ack_provisional and company_id) or job_active()):
        put("approval", freeze(digest_now, company_id, [a.key for a in write_set], provisional))
        st.rerun()

    hosted_ok = is_local_request() or login_required()
    live_reasons = []
    if not config.allow_live:
        live_reasons.append("QUICKHR_ALLOW_LIVE is false")
    if not valid:
        live_reasons.append("no valid frozen approval")
    if not config.has_credentials:
        live_reasons.append("credentials missing")
    if not hosted_ok:
        live_reasons.append("hosted app is not behind the APP_PASSWORD gate")
    if not RUN_HERE:
        live_reasons.append("no browser on this server")
    if st.session_state.pop(P + "reset_confirm", False):
        st.session_state.pop(P + "confirm_live", None)
    confirm_live = st.checkbox(
        f"Write {approval.count if valid else 0} assignments to {S.COMPANY_NAME} now", key=P + "confirm_live",
        disabled=bool(live_reasons),
    )
    if st.button("Apply selected", type="primary", icon=":material/send:",
                 disabled=bool(live_reasons) or not confirm_live or job_active()):
        put("reset_confirm", True)
        start_run(MODE_APPLY)
    if live_reasons:
        st.caption("Live apply unavailable: " + "; ".join(live_reasons) + ".")

if st.session_state.pop(P + "discover_request", False) and not job_active():
    progress, stop, otp = Progress(), threading.Event(), queue.Queue()
    holder: dict = {}

    def discover() -> None:
        holder["directory"] = run_discovery(site_factory, config.email, config.password, company_id, progress, otp)

    thread = threading.Thread(target=discover, name="quickhr-discovery", daemon=True)
    thread.start()
    put("job", {"thread": thread, "progress": progress, "stop": stop, "otp": otp, "mode": "DISCOVERY",
                "finalised": False, "holder": holder})


# --- 7. Progress ----------------------------------------------------------------------------------------
def progress_panel() -> None:
    job = ss("job")
    if not job:
        return
    snap = job["progress"].snapshot()
    alive = job["thread"].is_alive()
    with st.container(border=True):
        st.markdown(f"**{job['mode'].title()} run** · {snap['state']}" + (f" · {snap['message']}" if snap["message"] else ""))
        if snap["total"]:
            st.progress(min(snap["done"] / snap["total"], 1.0), text=f"{snap['done']} / {snap['total']}")
        if snap["current"]:
            st.caption(f"Current: {snap['current']}")
        if alive and snap["state"] == "AWAITING_OTP":
            with st.form(P + "otp_form", clear_on_submit=True):
                code = st.text_input("Verification code from your authenticator / email", type="password")
                if st.form_submit_button("Submit code") and code.strip():
                    job["otp"].put(code.strip())
        if alive and st.button("Stop after the current item", icon=":material/stop_circle:"):
            job["stop"].set()
        with st.expander("Run log"):
            st.code("\n".join(snap["log"][-60:]) or "—")
        if snap["observed_labels"]:
            st.caption("Rendered labels seen: " + "; ".join(f"{k}: {v}" for k, v in snap["observed_labels"].items()))
    if not alive and not job["finalised"]:
        job["finalised"] = True
        if job["mode"] == "DISCOVERY" and job.get("holder", {}).get("directory"):
            put("directory", job["holder"]["directory"])
        st.rerun(scope="app")


st.fragment(run_every=1.0 if job_active() else None)(progress_panel)()

# --- 8. Reports --------------------------------------------------------------------------------------------
step("5 · Results and reconciliation")
counts = pd.Series([results[a.key][0] for a in plan.ready if a.key in results]).value_counts()
if not counts.empty:
    st.dataframe(counts.reindex([s for s in ALL_STATUSES if s in counts.index]).rename("count").to_frame().T,
                 width="stretch")


def report_frames() -> dict[str, pd.DataFrame]:
    assignments = pd.DataFrame([{k: v for k, v in row(a).items() if k != "Select"} for a in plan.assignments])
    review = pd.DataFrame([{"Category": r.category, "Date": r.day.isoformat(), "Names": " / ".join(r.names),
                            "Staff ID": r.staff_id, "Cells": ", ".join(r.source_cells), "Stations": ", ".join(r.stations),
                            "Reason": r.reason, "Suggestions": "; ".join(r.suggestions)} for r in plan.review])
    manual = pd.DataFrame([{"Date": a.day.isoformat(), "Name": a.matched_name, "Staff ID": a.staff_id,
                            "Template": a.template_code, "Cells": ", ".join(a.source_cells), "Flags": " | ".join(a.flags),
                            "Day notes": " · ".join(rule_for(a.day, rules).notes),
                            "Result": results.get(a.key, ("", ""))[0]} for a in plan.manual_adjustments])
    cells = pd.DataFrame([{**vars(i), "day": i.day.isoformat() if i.day else ""} for i in parsed.issues])
    return {"Assignments": assignments, "Review": review, "Manual adjustments": manual, "Excluded and quarantined": cells}


r1, r2, r3 = st.columns(3)
frames = report_frames()
r1.download_button("Reconciliation report (XLSX)", to_xlsx(frames), f"quickhr_reconciliation_{date.today():%Y%m%d}.xlsx",
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", icon=":material/download:")
r2.download_button("Assignments (CSV)", to_csv(frames["Assignments"]), "quickhr_assignments.csv", "text/csv",
                   icon=":material/download:")
r3.download_button("Checkpoint (JSON)", journal.to_json().encode(), "quickhr_checkpoint.json", "application/json",
                   icon=":material/save:", help="Download after every live run; hosted storage is temporary.")
with st.expander("Import a checkpoint"):
    checkpoint = st.file_uploader("Checkpoint JSON", type=["json"], key=P + "checkpoint_upload")
    if checkpoint is not None and st.button("Merge checkpoint", disabled=job_active()):
        try:
            journal.merge(Journal.from_json(checkpoint.getvalue().decode("utf-8"), company_id))
            st.success("Checkpoint merged. In-flight items are marked UNKNOWN and are reconciled first on the next run.")
        except ValueError as exc:
            st.error(str(exc))

if plan.manual_adjustments:
    note(f"{len(plan.manual_adjustments)} planned assignments need manual time edits in QuickHR after they are saved "
         "(see the 'Manual adjustments' sheet in the report). Reruns never overwrite edited cards.")

st.divider()
if st.button("Clear this session's data", icon=":material/delete:", disabled=job_active(),
             help="Forgets the workbook, directory, aliases, selection and journal file for this session."):
    clear_session()
    st.rerun()
