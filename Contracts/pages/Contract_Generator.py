"""Contracts: one page for every contract template, for one person or many."""

import datetime
import hashlib
from pathlib import Path

import pandas as pd
import streamlit as st

from Contracts.document_profiles import PROFILES, PROFILES_BY_KEY, DocumentProfile, FieldSpec, profile_settings
from Contracts.generators.dynamic_generator import (
    FIELD_TYPES,
    OUTPUT_DOCX,
    OUTPUT_PDF,
    REQUIRED_SUFFIX,
    TEMPLATES_DIR,
    TYPE_DATE,
    TYPE_MONEY,
    TYPE_NUMBER,
    TYPE_TIME,
    FieldSetting,
    RowContext,
    blank_rows,
    build_row_contexts,
    build_shared_context,
    build_single_context,
    clean_rows,
    context_problems,
    default_date_for,
    default_filename_pattern,
    default_settings,
    generate_contracts,
    match_uploaded_columns,
    per_row_settings,
    post_processor_for,
    render_filename,
    validate_filename_pattern,
)
from Contracts.shared.pdf_utils import PdfConverterStatus, get_pdf_converter_status
from Contracts.shared.template_lint import SEVERITY_WARNING, PreparedTemplate, prepare_template
from workspace_style import page_header, section

UPLOAD = "upload"
ONE, MANY = "one", "many"
MIME = {
    OUTPUT_PDF: "application/pdf",
    OUTPUT_DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

page_header(
    "Contracts",
    "Pick a document, fill it in once or for a whole list of people, and download it as PDF or Word.",
)


@st.cache_data(show_spinner=False, max_entries=32)
def cached_prepare(template_bytes: bytes) -> PreparedTemplate:
    return prepare_template(template_bytes, ())


@st.cache_data(show_spinner=False, ttl=600)
def cached_converter_status() -> PdfConverterStatus:
    # Looking for Word/LibreOffice touches the registry and PATH; no need on every click.
    return get_pdf_converter_status()


def read_uploaded_rows(uploaded) -> pd.DataFrame:
    if uploaded.name.lower().endswith(".csv"):
        return pd.read_csv(uploaded, dtype=str, keep_default_na=False)
    return pd.read_excel(uploaded, dtype=str)


def field_input(setting: FieldSetting, spec: FieldSpec | None, key: str) -> object:
    label = setting.label + ("" if setting.required else " (optional)")
    default = spec.default if spec else None
    if setting.field_type == TYPE_DATE:
        return st.date_input(label, value=default or default_date_for(setting.name), key=key, format="DD/MM/YYYY")
    if setting.field_type == TYPE_TIME:
        return st.time_input(label, value=default, key=key)
    if setting.field_type == TYPE_MONEY:
        return st.number_input(label, value=default, min_value=0.0, step=10.0, format="%.2f", key=key)
    if setting.field_type == TYPE_NUMBER:
        return st.number_input(label, value=default, min_value=0, step=1, key=key)
    if spec and spec.multiline:
        return st.text_area(label, value=default or "", key=key, height=100)
    return st.text_input(label, value=default or "", key=key)


def field_form(settings: list[FieldSetting], profile: DocumentProfile | None, key_prefix: str) -> dict[str, object]:
    """Inputs grouped into bordered sections, three per row."""
    specs = profile.fields if profile else {}
    sections: dict[str, list[FieldSetting]] = {}
    for setting in settings:
        spec = specs.get(setting.name)
        sections.setdefault(spec.section if spec else "Details", []).append(setting)

    values: dict[str, object] = {}
    for title, section_settings in sections.items():
        with st.container(border=True):
            section(title)
            columns = st.columns(3)
            for position, setting in enumerate(section_settings):
                with columns[position % 3]:
                    values[setting.name] = field_input(
                        setting, specs.get(setting.name), f"{key_prefix}_{setting.name}_{setting.field_type}"
                    )
    return values


# --------------------------------------------------------------------------- #
# 1. Document
# --------------------------------------------------------------------------- #

options = [profile.key for profile in PROFILES] + [UPLOAD]
requested = st.query_params.get("doc")
if requested in options and requested != st.session_state.get("contracts_last_doc_param"):
    st.session_state["contracts_doc"] = requested
st.session_state.setdefault("contracts_doc", options[0])

doc_key = st.pills(
    "Document",
    options,
    format_func=lambda key: "Upload your own" if key == UPLOAD else PROFILES_BY_KEY[key].title,
    required=True,
    key="contracts_doc",
)
st.query_params["doc"] = doc_key
st.session_state["contracts_last_doc_param"] = doc_key

profile = PROFILES_BY_KEY.get(doc_key)
if profile is not None:
    st.caption(profile.description)
    template_filename = Path(profile.template).name
    template_bytes = (TEMPLATES_DIR / profile.template).read_bytes()
else:
    uploaded_template = st.file_uploader("Word template with {{ placeholders }} (.docx)", type=["docx"])
    if uploaded_template is None:
        st.info(
            "Upload any .docx with {{ field_name }} placeholders. To keep a template permanently, "
            "commit it into `Contracts/templates/<Folder>/` and add it to `Contracts/document_profiles.py`."
        )
        st.stop()
    template_filename = uploaded_template.name
    template_bytes = uploaded_template.getvalue()

template_id = hashlib.sha1(template_bytes).hexdigest()[:12]
try:
    prepared = cached_prepare(template_bytes)
except Exception as exc:
    st.error(f"This file could not be opened as a Word template: {type(exc).__name__}: {exc}")
    st.stop()

if prepared.issues:
    with st.expander(f"Template check: {len(prepared.issues)} item(s) to look at", expanded=bool(prepared.blocking_issues)):
        st.dataframe(pd.DataFrame([issue.as_dict() for issue in prepared.issues]), hide_index=True, width="stretch")
for issue in prepared.blocking_issues:
    st.error(f"Template problem: {issue.found_text} ({issue.location}): {issue.problem}. {issue.action}")
if prepared.blocking_issues:
    st.stop()
if prepared.count(SEVERITY_WARNING) and not st.checkbox("I've checked the template warnings above and they look right"):
    st.stop()
if not prepared.fields:
    st.warning("This template has no {{ fields }} to fill.")
    st.stop()

if profile is not None:
    settings = profile_settings(profile, prepared.fields)
    person, people = profile.person, profile.people
else:
    person, people = "person", "people"
    defaults = default_settings(prepared.fields)
    with st.expander("Field settings", expanded=False):
        st.caption("Types are guessed from the field names. Untick 'Same for everyone' for fields that change per person.")
        edited = st.data_editor(
            pd.DataFrame(
                [
                    {"Field": s.label, "Type": s.field_type, "Same for everyone": s.shared, "Required": s.required}
                    for s in defaults
                ],
                index=[s.name for s in defaults],
            ),
            key=f"contracts_fields_{template_id}",
            hide_index=True,
            width="stretch",
            disabled=["Field"],
            column_config={"Type": st.column_config.SelectboxColumn("Type", options=list(FIELD_TYPES), required=True)},
        )
    settings = [
        FieldSetting(
            name=s.name,
            label=s.label,
            field_type=str(edited.loc[s.name, "Type"] or s.field_type),
            shared=bool(edited.loc[s.name, "Same for everyone"]),
            required=bool(edited.loc[s.name, "Required"]),
            derived_from=s.derived_from,
        )
        for s in defaults
    ]

input_settings = [setting for setting in settings if setting.derived_from is None]
key_prefix = f"contracts_{doc_key}_{template_id}"

# --------------------------------------------------------------------------- #
# 2. One or many
# --------------------------------------------------------------------------- #

mode = st.segmented_control(
    "Who is it for?",
    [ONE, MANY],
    format_func=lambda value: f"One {person}" if value == ONE else f"Many {people}",
    required=True,
    default=ONE,
    key="contracts_mode",
)

# --------------------------------------------------------------------------- #
# 3. Details
# --------------------------------------------------------------------------- #

errors: list[str] = []
if mode == ONE:
    values = field_form(input_settings, profile, f"{key_prefix}_one")
    context, errors = build_single_context(settings, values)
    identifier = next((context[s.name] for s in settings if not s.shared and context.get(s.name)), person)
    ready_rows = [] if errors else [RowContext(1, identifier, context)]
else:
    shared_settings = [setting for setting in input_settings if setting.shared]
    row_settings = per_row_settings(settings)
    if shared_settings:
        st.markdown(f"**Same for every {person}**")
        shared_values = field_form(shared_settings, profile, f"{key_prefix}_shared")
    else:
        shared_values = {}
    shared_context, errors = build_shared_context(settings, shared_values)
    errors += context_problems(shared_context, settings)

    with st.container(border=True):
        section(f"One row per {person}")
        if not row_settings:
            st.info("Every field is the same for everyone. Untick some in 'Field settings' to add rows.")
            st.stop()
        row_labels = [setting.label for setting in row_settings]
        upload_col, template_col = st.columns([3, 1], vertical_alignment="bottom")
        rows_file = upload_col.file_uploader(
            "Upload a spreadsheet (optional)", type=["csv", "xlsx", "xls"], key=f"{key_prefix}_rows_upload"
        )
        template_col.download_button(
            "Blank spreadsheet",
            data=pd.DataFrame(columns=row_labels).to_csv(index=False).encode("utf-8"),
            file_name=f"{Path(template_filename).stem} - {people.title()}.csv",
            mime="text/csv",
            icon=":material/download:",
            width="stretch",
        )
        initial_rows, source_id = blank_rows(settings, count=5), "paste"
        if rows_file is not None:
            try:
                initial_rows, unmatched, missing = match_uploaded_columns(read_uploaded_rows(rows_file), settings)
                source_id = rows_file.file_id
                if unmatched:
                    st.info(f"Ignored columns that don't match any field: {', '.join(unmatched)}")
                if missing:
                    st.warning(f"No column found for: {', '.join(missing)}. You can fill them in below.")
            except Exception as exc:
                st.error(f"The spreadsheet could not be read: {type(exc).__name__}: {exc}")
        st.caption("Type here or paste rows copied from Excel / Google Sheets. Dates like 1/7/2026.")
        edited_rows = st.data_editor(
            initial_rows,
            key=f"{key_prefix}_rows_{source_id}",
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            column_config={label: st.column_config.TextColumn(label) for label in row_labels},
        )
        rows = clean_rows(edited_rows, row_labels)
        ready_rows, row_errors = build_row_contexts(rows, settings, shared_context)
        if not row_errors.empty:
            st.warning(f"{len(row_errors)} row(s) have problems and will be skipped.")
            st.dataframe(row_errors, hide_index=True, width="stretch")

# --------------------------------------------------------------------------- #
# 4. Generate
# --------------------------------------------------------------------------- #

converter_status = cached_converter_status()
with st.container(border=True):
    section("Download")
    format_col, name_col = st.columns([1, 2])
    output_format = format_col.segmented_control(
        "Format",
        [OUTPUT_PDF, OUTPUT_DOCX],
        format_func=lambda value: "PDF" if value == OUTPUT_PDF else "Word (DOCX)",
        required=True,
        default=OUTPUT_PDF if converter_status.available else OUTPUT_DOCX,
        key="contracts_output_format",
    )
    pattern = name_col.text_input(
        "File name",
        value=profile.filename_pattern if profile else default_filename_pattern(template_filename, settings),
        key=f"{key_prefix}_filename",
        help="Use {{ Field }} to insert a value, e.g. AMS - CFS - {{ Full Name }}",
    )
    errors += validate_filename_pattern(pattern, settings)
    if output_format == OUTPUT_PDF and not converter_status.available:
        errors.append(
            "PDF needs Microsoft Word (Windows) or LibreOffice (Mac/Linux/Cloud), and neither was found. "
            "Choose Word (DOCX) instead."
        )

    if not errors and ready_rows:
        st.caption(f"File name: {render_filename(pattern, ready_rows[0].context, settings, output_format)}")
    missing = [error.removesuffix(REQUIRED_SUFFIX) for error in errors if error.endswith(REQUIRED_SUFFIX)]
    if missing:
        st.info(f"Still needed: {', '.join(missing)}", icon=":material/edit_note:")
    for error in errors:
        if not error.endswith(REQUIRED_SUFFIX):
            st.error(error)
    if mode == MANY and not ready_rows and not errors:
        st.info(f"Add at least one complete {person} row above.")

    count = len(ready_rows)
    signature = hashlib.sha256(
        repr((template_id, output_format, pattern, [sorted(row.context.items()) for row in ready_rows])).encode()
    ).hexdigest()
    button_label = "Create document" if count <= 1 else f"Create {count} documents"
    if st.button(button_label, type="primary", width="stretch", disabled=bool(errors) or not count, icon=":material/draft:"):
        st.session_state.pop("contracts_result", None)
        progress = st.progress(0.0, text="Starting")
        try:
            batch = generate_contracts(
                prepared,
                ready_rows,
                pattern,
                settings,
                progress,
                post_processor_for(template_filename),
                output_format,
            )
            st.session_state["contracts_result"] = {
                "signature": signature,
                "batch": batch,
                "zip_name": f"{Path(template_filename).stem} - {datetime.date.today():%Y-%m-%d}.zip",
                "mime": MIME[output_format],
            }
        except Exception as exc:
            st.error(f"The document could not be created: {type(exc).__name__}: {exc}")
        finally:
            progress.empty()

    result = st.session_state.get("contracts_result")
    if result and result["signature"] == signature:
        batch = result["batch"]
        if batch.failures:
            st.warning(f"{len(batch.files)} created, {len(batch.failures)} failed.")
            st.dataframe([failure.as_dict() for failure in batch.failures], hide_index=True, width="stretch")

        as_zip = len(batch.files) > 1 and st.toggle(
            "Download as one ZIP", value=True, key="contracts_as_zip",
            help="Turn off to download each document separately.",
        )
        if as_zip:
            st.download_button(
                f"Download {len(batch.files)} documents (ZIP)",
                data=batch.zip_bytes(),
                file_name=result["zip_name"],
                mime="application/zip",
                type="primary",
                icon=":material/folder_zip:",
                width="stretch",
            )
        else:
            for index, generated in enumerate(batch.files):
                st.download_button(
                    generated.name,
                    data=generated.data,
                    file_name=generated.name,
                    mime=result["mime"],
                    type="primary" if len(batch.files) == 1 else "secondary",
                    icon=":material/download:",
                    width="stretch",
                    key=f"contracts_download_{index}",
                )
    elif result:
        st.caption("Details changed since the last download. Create it again to get the latest version.")
