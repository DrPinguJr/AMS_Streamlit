"""Generic generator for any ``{{ placeholder }}`` Word template.

No Streamlit imports here: the page in ``Contracts/pages/Contract_Generator.py``
drives this module.
"""

from __future__ import annotations

import datetime
import functools
import logging
import re
import tempfile
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd
from docxtpl import DocxTemplate
from jinja2 import Environment

from Contracts.generators.cfs_layout import apply_cfs_pagination
from Contracts.shared.file_utils import create_zip_from_bytes, sanitize_filename
from Contracts.shared.formatting import (
    end_of_month,
    format_contract_date,
    format_contract_time,
    money_to_words,
    number_to_words,
)
from Contracts.shared.pdf_utils import convert_docx_files_to_pdf
from Contracts.shared.template_lint import (
    PreparedTemplate,
    TemplateField,
    canonical_key,
    find_leftover_template_text,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = PROJECT_ROOT / "Contracts" / "templates"
LOGGER = logging.getLogger(__name__)

TYPE_TEXT = "Text"
TYPE_UPPER = "UPPERCASE"
TYPE_DATE = "Date"
TYPE_TIME = "Time"
TYPE_MONEY = "Money"
TYPE_NUMBER = "Number"
FIELD_TYPES = (TYPE_TEXT, TYPE_UPPER, TYPE_DATE, TYPE_TIME, TYPE_MONEY, TYPE_NUMBER)
WORDS_SUFFIX = "_words"

REQUIRED_SUFFIX = " is required."

OUTPUT_PDF = "pdf"
OUTPUT_DOCX = "docx"

MONEY_WORDS = {"fee", "fees", "amount", "salary", "price", "cost", "pay", "rate", "allowance", "sgd"}
UPPER_WORDS = {"nric", "fin", "passport", "uen"}

# Template-specific post-processing on the rendered python-docx Document,
# keyed by template filename.
PostProcessor = Callable[[object], None]
POST_PROCESSORS: dict[str, PostProcessor] = {
    "AMS - CFS - REB - Template.docx": apply_cfs_pagination,
}


@dataclass(frozen=True)
class FieldSetting:
    """How the user wants one template field filled."""

    name: str
    label: str
    field_type: str
    shared: bool
    required: bool = True
    # Set for ``<field>_words``: filled automatically from ``<field>``, never asked for.
    derived_from: str | None = None


@dataclass(frozen=True)
class RowContext:
    row_number: int
    identifier: str
    context: dict[str, str]


# --------------------------------------------------------------------------- #
# Template library
# --------------------------------------------------------------------------- #


def list_library_templates(root: Path = TEMPLATES_DIR) -> list[Path]:
    """Every committed ``.docx`` template (Word lock files excluded)."""
    if not root.exists():
        return []
    return sorted(
        path for path in root.rglob("*.docx") if path.is_file() and not path.name.startswith("~$")
    )


def library_label(path: Path, root: Path = TEMPLATES_DIR) -> str:
    try:
        return str(path.relative_to(root)).replace("\\", "/")
    except ValueError:
        return path.name


def post_processor_for(template_filename: str) -> PostProcessor | None:
    return POST_PROCESSORS.get(Path(template_filename).name)


# --------------------------------------------------------------------------- #
# Field types
# --------------------------------------------------------------------------- #


def _name_words(name: str) -> set[str]:
    return set(filter(None, re.split(r"[^0-9a-z]+", name.lower())))


def infer_field_type(name: str) -> str:
    """Guess a field type from its name: ``*_date`` -> Date, ``*_fee`` -> Money, ..."""
    words = _name_words(name)
    if "date" in words or "dob" in words:
        return TYPE_DATE
    if "time" in words:
        return TYPE_TIME
    if words & MONEY_WORDS:
        return TYPE_MONEY
    if words & UPPER_WORDS:
        return TYPE_UPPER
    return TYPE_TEXT


def default_settings(fields: Iterable[TemplateField]) -> list[FieldSetting]:
    """Dates, times and money default to "same for all"; text defaults to per row.

    ``amount_words`` next to ``amount`` is derived from it rather than typed in.
    """
    fields = list(fields)
    names = {template_field.name for template_field in fields}
    settings = []
    for template_field in fields:
        base = template_field.name.removesuffix(WORDS_SUFFIX)
        derived_from = base if template_field.name.endswith(WORDS_SUFFIX) and base in names else None
        field_type = infer_field_type(derived_from or template_field.name)
        settings.append(
            FieldSetting(
                name=template_field.name,
                label=template_field.label,
                field_type=field_type,
                shared=field_type in {TYPE_DATE, TYPE_TIME, TYPE_MONEY},
                derived_from=derived_from,
            )
        )
    return settings


def default_date_for(name: str, today: datetime.date | None = None) -> datetime.date:
    today = today or datetime.date.today()
    return end_of_month(today) if "end" in _name_words(name) else today


DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d %B, %Y",
    "%B %d, %Y",
)
TIME_FORMATS = ("%H:%M", "%H:%M:%S", "%I:%M%p", "%I%p", "%I:%M:%S%p", "%H%M")


def parse_date(value: object) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value).strip()
    for date_format in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a date I can read (use e.g. 1/7/2026 or 2026-07-01)")


def parse_time(value: object) -> datetime.time:
    if isinstance(value, datetime.datetime):
        return value.time()
    if isinstance(value, datetime.time):
        return value
    text = str(value).strip()
    compact = text.lower().replace(".", "").replace(" ", "")
    for time_format in TIME_FORMATS:
        try:
            return datetime.datetime.strptime(compact, time_format).time()
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a time I can read (use e.g. 14:00 or 2:00 pm)")


def parse_money(value: object) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = re.sub(r"(?i)sgd|s\$|\$|,|\s", "", str(value))
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"'{value}' is not an amount I can read (use e.g. 20 or 1,234.50)") from None


def parse_whole_number(value: object) -> int:
    number = parse_money(value)
    if not number.is_integer():
        raise ValueError(f"'{value}' is not a whole number")
    return int(number)


def format_value(value: object, field_type: str) -> str:
    """Turn a raw cell or widget value into the text placed in the contract."""
    if field_type == TYPE_DATE:
        return format_contract_date(parse_date(value))
    if field_type == TYPE_TIME:
        return format_contract_time(parse_time(value))
    if field_type == TYPE_MONEY:
        return f"{parse_money(value):,.2f}"
    if field_type == TYPE_NUMBER:
        return str(parse_whole_number(value))
    text = str(value).strip()
    return text.upper() if field_type == TYPE_UPPER else text


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip() == ""


# --------------------------------------------------------------------------- #
# Row data
# --------------------------------------------------------------------------- #


def per_row_settings(settings: Iterable[FieldSetting]) -> list[FieldSetting]:
    return [setting for setting in settings if not setting.shared and setting.derived_from is None]


def fill_derived_fields(context: dict[str, str], settings: Iterable[FieldSetting]) -> None:
    """Write ``<field>_words`` from its formatted number, e.g. 3,500.00 -> Three Thousand Five Hundred."""
    for setting in settings:
        if setting.derived_from is None:
            continue
        source = context.get(setting.derived_from, "")
        if not source:
            context[setting.name] = ""
        elif setting.field_type == TYPE_MONEY:
            context[setting.name] = money_to_words(parse_money(source))
        else:
            context[setting.name] = number_to_words(parse_whole_number(source))


def context_problems(context: dict[str, str], settings: Iterable[FieldSetting]) -> list[str]:
    """Checks that span fields: an end date may not fall before its start date."""
    labels = {setting.name: setting.label for setting in settings}
    if context.get("start_date") and context.get("end_date"):
        if parse_date(context["end_date"]) < parse_date(context["start_date"]):
            return [f"{labels.get('end_date', 'End Date')} cannot be earlier than {labels.get('start_date', 'Start Date')}."]
    return []


def _value_problem(setting: FieldSetting, value: object) -> str | None:
    if setting.required and setting.field_type == TYPE_MONEY and parse_money(value) <= 0:
        return f"{setting.label} must be greater than zero."
    return None


def clean_rows(data: object, labels: list[str]) -> pd.DataFrame:
    """Table rows as stripped text in ``labels`` order, with fully blank rows dropped."""
    rows = pd.DataFrame(data if data is not None else [], columns=labels).reindex(columns=labels)
    rows = rows.fillna("").astype(str)
    for label in labels:
        rows[label] = rows[label].str.strip()
    return rows[~(rows == "").all(axis=1)].reset_index(drop=True)


def blank_rows(settings: Iterable[FieldSetting], count: int = 10) -> pd.DataFrame:
    columns = [setting.label for setting in per_row_settings(settings)]
    return pd.DataFrame([{column: "" for column in columns} for _ in range(count)], columns=columns)


def match_uploaded_columns(
    data: pd.DataFrame, settings: Iterable[FieldSetting]
) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Map uploaded headers onto per-row fields, forgiving case/space/underscore.

    Returns ``(dataframe with field-label columns, unmatched upload headers,
    per-row field labels with no matching column)``.
    """
    rows = per_row_settings(settings)
    by_key: dict[str, str] = {}
    for setting in rows:
        for candidate in (setting.label, setting.name):
            key = canonical_key(candidate)
            if key:
                by_key.setdefault(key, setting.label)

    renamed: dict[str, str] = {}
    unmatched: list[str] = []
    for column in data.columns:
        target = by_key.get(canonical_key(str(column)) or "")
        if target and target not in renamed.values():
            renamed[column] = target
        else:
            unmatched.append(str(column))

    matched = data.rename(columns=renamed)
    labels = [setting.label for setting in rows]
    missing = [label for label in labels if label not in matched.columns]
    for label in missing:
        matched[label] = ""
    matched = matched[labels].fillna("").astype(str)
    for label in labels:
        matched[label] = matched[label].str.strip()
    matched = matched[~(matched == "").all(axis=1)].reset_index(drop=True)
    return matched, unmatched, missing


def build_shared_context(
    settings: Iterable[FieldSetting], shared_values: dict[str, object]
) -> tuple[dict[str, str], list[str]]:
    context: dict[str, str] = {}
    errors: list[str] = []
    for setting in settings:
        if not setting.shared or setting.derived_from is not None:
            continue
        value = shared_values.get(setting.name)
        if _is_blank(value):
            if setting.required:
                errors.append(f"{setting.label}{REQUIRED_SUFFIX}")
            context[setting.name] = ""
            continue
        try:
            context[setting.name] = format_value(value, setting.field_type)
            if problem := _value_problem(setting, value):
                errors.append(problem)
        except ValueError as exc:
            errors.append(f"{setting.label}: {exc}")
    return context, errors



def build_single_context(
    settings: Iterable[FieldSetting], values: dict[str, object]
) -> tuple[dict[str, str], list[str]]:
    """Context for one contract where every field comes from the form."""
    settings = [replace(setting, shared=True) for setting in settings]
    context, errors = build_shared_context(settings, values)
    try:
        fill_derived_fields(context, settings)
        errors.extend(context_problems(context, settings))
    except ValueError as exc:
        errors.append(str(exc))
    return context, errors

def build_row_contexts(
    rows: pd.DataFrame,
    settings: Iterable[FieldSetting],
    shared_context: dict[str, str],
) -> tuple[list[RowContext], pd.DataFrame]:
    """Validate each row; return ready rows and a table of row errors."""
    settings = list(settings)
    row_fields = per_row_settings(settings)
    identifier_field = next(
        (s for s in row_fields if s.field_type in {TYPE_TEXT, TYPE_UPPER}),
        row_fields[0] if row_fields else None,
    )
    ready: list[RowContext] = []
    errors: list[dict[str, object]] = []

    for position, (index, row) in enumerate(rows.iterrows(), start=1):
        row_number = _display_row_number(index, position)
        context = dict(shared_context)
        problems: list[str] = []
        for setting in row_fields:
            value = row.get(setting.label, "")
            if _is_blank(value):
                if setting.required:
                    problems.append(f"Missing {setting.label}")
                context[setting.name] = ""
                continue
            try:
                context[setting.name] = format_value(value, setting.field_type)
                if problem := _value_problem(setting, value):
                    problems.append(problem)
            except ValueError as exc:
                problems.append(f"{setting.label}: {exc}")
        if not problems:
            try:
                fill_derived_fields(context, settings)
                problems.extend(context_problems(context, settings))
            except ValueError as exc:
                problems.append(str(exc))

        identifier = ""
        if identifier_field is not None:
            identifier = str(row.get(identifier_field.label, "") or "").strip()
        identifier = identifier or f"Row {row_number}"

        if problems:
            errors.append({"Row Number": row_number, "Row": identifier, "Issue": "; ".join(problems)})
        else:
            ready.append(RowContext(row_number=row_number, identifier=identifier, context=context))

    return ready, pd.DataFrame(errors, columns=["Row Number", "Row", "Issue"])


# --------------------------------------------------------------------------- #
# File names
# --------------------------------------------------------------------------- #

FILENAME_TOKEN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def default_filename_pattern(template_filename: str, settings: Iterable[FieldSetting]) -> str:
    stem = Path(template_filename).stem
    stem = re.sub(r"[\s_-]*template$", "", stem, flags=re.IGNORECASE).strip(" -_") or stem
    rows = per_row_settings(settings)
    first = next((s for s in rows if s.field_type in {TYPE_TEXT, TYPE_UPPER}), rows[0] if rows else None)
    return f"{stem} - {{{{ {first.label} }}}}" if first else stem


def _resolve_token(token: str, settings: Iterable[FieldSetting]) -> FieldSetting | None:
    key = canonical_key(token)
    for setting in settings:
        if token in {setting.name, setting.label} or key in {
            canonical_key(setting.name),
            canonical_key(setting.label),
        }:
            return setting
    return None


def validate_filename_pattern(pattern: str, settings: Iterable[FieldSetting]) -> list[str]:
    settings = list(settings)
    errors = []
    if not pattern.strip():
        errors.append("File name pattern cannot be blank.")
    for token in FILENAME_TOKEN.findall(pattern):
        if _resolve_token(token, settings) is None:
            errors.append(f"File name uses {{{{ {token} }}}}, which is not a field in this template.")
    return errors


def render_filename(
    pattern: str,
    context: dict[str, str],
    settings: Iterable[FieldSetting],
    extension: str = OUTPUT_PDF,
) -> str:
    settings = list(settings)

    def substitute(match: re.Match) -> str:
        setting = _resolve_token(match.group(1), settings)
        return context.get(setting.name, "") if setting else ""

    name = sanitize_filename(FILENAME_TOKEN.sub(substitute, pattern))
    for suffix in (".pdf", ".docx"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)].rstrip(" .") or "Contract"
    return f"{name}.{extension}"


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


@functools.lru_cache(maxsize=32)
def _patched_xml(src_xml: str) -> str:
    # DocxTemplate.patch_xml only rewrites its argument, so it is safe to share.
    return DocxTemplate.patch_xml(None, src_xml)


class _CompiledTemplateCache(Environment):
    """Compile each distinct template XML once instead of once per contract."""

    def __init__(self) -> None:
        super().__init__(autoescape=True)
        self._compiled = functools.lru_cache(maxsize=32)(super().from_string)

    def from_string(self, source, globals=None, template_class=None):
        if globals is None and template_class is None:
            return self._compiled(source)
        return super().from_string(source, globals, template_class)


class _FastDocxTemplate(DocxTemplate):
    def patch_xml(self, src_xml: str) -> str:
        return _patched_xml(src_xml)

    def map_tree(self, tree) -> None:
        # Moving the rendered children into the existing <w:body> gives the same
        # XML as docxtpl's whole-body swap, ~10x faster on long templates.
        body = self.docx._element.body
        for child in list(body):
            body.remove(child)
        body.extend(list(tree))


# autoescape keeps values such as "Blk 1 & 2" from corrupting the Word XML.
_JINJA = _CompiledTemplateCache()


@dataclass(frozen=True)
class GeneratedFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class ContractFailure:
    """One contract that could not be rendered or converted."""

    row_number: int
    identifier: str
    exception_type: str
    message: str

    def as_dict(self) -> dict[str, str | int]:
        return {
            "Row Number": self.row_number,
            "Name": self.identifier,
            "Error Type": self.exception_type,
            "Error Message": self.message,
        }


@dataclass(frozen=True)
class ContractBatch:
    files: tuple[GeneratedFile, ...]
    failures: tuple[ContractFailure, ...]

    def zip_bytes(self) -> bytes | None:
        return create_zip_from_bytes([(f.name, f.data) for f in self.files]) if self.files else None


def _display_row_number(row_index: object, position: int) -> int:
    try:
        return int(row_index) + 1
    except (TypeError, ValueError, OverflowError):
        return position


def _unique_filename(filename: str, used_names: set[str]) -> str:
    """Add (2), (3), ... when two contracts would share a file name."""
    candidate = filename
    stem, suffix = Path(filename).stem, Path(filename).suffix
    counter = 2
    while candidate.casefold() in used_names:
        candidate = f"{stem} ({counter}){suffix}"
        counter += 1
    used_names.add(candidate.casefold())
    return candidate


def render_contract_docx(
    prepared: PreparedTemplate,
    context: dict[str, str],
    post_processor: PostProcessor | None = None,
) -> bytes:
    """Render one contract and fail loudly if any template text survived."""
    template = _FastDocxTemplate(BytesIO(prepared.cleaned_bytes))
    template.render(context, _JINJA, autoescape=True)
    if post_processor is not None:
        post_processor(template.docx)
    rendered = BytesIO()
    template.save(rendered)

    docx_bytes = rendered.getvalue()
    leftovers = find_leftover_template_text(docx_bytes, prepared.literal_texts)
    if leftovers:
        shown = ", ".join(f"'{text}'" for text in leftovers[:5])
        raise RuntimeError(f"Leftover template text in the output: {shown}")
    return docx_bytes


def _failure(row: RowContext, exc: Exception) -> ContractFailure:
    LOGGER.error("Contract generation failed for row %s (%s)", row.row_number, row.identifier, exc_info=exc)
    return ContractFailure(
        row_number=row.row_number,
        identifier=row.identifier,
        exception_type=type(exc).__name__,
        message=str(exc).strip() or "No error details were returned.",
    )


def generate_contracts(
    prepared: PreparedTemplate,
    rows: list[RowContext],
    filename_pattern: str,
    settings: Iterable[FieldSetting],
    progress=None,
    post_processor: PostProcessor | None = None,
    output_format: str = OUTPUT_PDF,
) -> ContractBatch:
    """Render every row, then convert them all to PDF in one converter launch.

    One bad row never stops the rest; it is reported in ``failures``.
    """
    settings = list(settings)
    total = len(rows)
    rendered: list[tuple[RowContext, bytes]] = []
    failures: list[ContractFailure] = []

    for position, row in enumerate(rows, start=1):
        if progress is not None:
            progress.progress((position - 1) / total * 0.5, text=f"Filling in document {position} of {total}")
        try:
            rendered.append((row, render_contract_docx(prepared, row.context, post_processor)))
        except Exception as exc:
            failures.append(_failure(row, exc))

    outputs: list[tuple[RowContext, bytes]] = rendered
    if output_format == OUTPUT_PDF and rendered:
        if progress is not None:
            progress.progress(0.5, text=f"Converting {len(rendered)} document(s) to PDF")
        outputs = []
        with tempfile.TemporaryDirectory(prefix="ams_contracts_") as directory:
            paths = []
            for position, (_, docx_bytes) in enumerate(rendered, start=1):
                path = Path(directory) / f"contract_{position}.docx"
                path.write_bytes(docx_bytes)
                paths.append(path)
            for (row, _), result in zip(rendered, convert_docx_files_to_pdf(paths, directory)):
                if isinstance(result, Exception):
                    failures.append(_failure(row, result))
                else:
                    outputs.append((row, result.read_bytes()))

    used_names: set[str] = set()
    files = tuple(
        GeneratedFile(
            _unique_filename(render_filename(filename_pattern, row.context, settings, output_format), used_names),
            data,
        )
        for row, data in sorted(outputs, key=lambda item: item[0].row_number)
    )
    if progress is not None:
        progress.progress(1.0, text=f"Created {len(files)} document(s)")
    return ContractBatch(files=files, failures=tuple(sorted(failures, key=lambda f: f.row_number)))
