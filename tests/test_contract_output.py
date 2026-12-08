"""What the Contracts page actually writes into each document.

The golden files in tests/golden/ were captured from the original dedicated CFS,
LOA and Service Agreement generators (now in archive/), so these tests prove the
unified page still produces exactly the same wording.
"""

from __future__ import annotations

import datetime
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from Contracts.document_profiles import PROFILES_BY_KEY, profile_settings
from Contracts.generators.cfs_layout import CFS_ANNEX_SECTION_HEADINGS, CFS_MAIN_SECTION_HEADINGS
from Contracts.generators.dynamic_generator import (
    TEMPLATES_DIR,
    build_single_context,
    post_processor_for,
    render_contract_docx,
)
from Contracts.shared.formatting import end_of_month, money_to_words, number_to_words
from Contracts.shared.template_lint import prepare_template


GOLDEN = Path(__file__).parent / "golden"
AGREEMENT = datetime.date(2026, 7, 1)
START = datetime.date(2026, 7, 6)
END = datetime.date(2026, 7, 31)

CFS_VALUES = {
    "contractor_name": "tan ah kow",
    "nric": "s1234567a",
    "residential_address": "Blk 1 Example Road #01-01\nSingapore 123456",
    "agreement_date": AGREEMENT,
    "start_date": START,
    "end_date": END,
    "service_start_time": datetime.time(14, 0),
    "service_end_time": datetime.time(17, 0),
    "service_fee": 20.0,
}
LOA_VALUES = {
    "letter_date": AGREEMENT,
    "commencement_date": START,
    "employee_name": "Jane Lim",
    "nric_fin": "s7654321b",
    "address_line_1": "10 Example Street",
    "address_line_2": "",
    "salutation_name": "Ms Lim",
    "job_title": "HR Executive",
    "department": "Human Resources",
    "supervisor_job_title": "HR Manager",
    "basic_salary": 3500.0,
    "signatory_name": "Lance",
    "signatory_job_title": "Director",
    "appendix_job_title": "HR Executive",
    "job_duty_1": "Recruitment",
    "job_duty_2": "Payroll",
    **{f"job_duty_{number}": "" for number in range(3, 8)},
}
SERVICE_AGREEMENT_VALUES = {
    "client_name": "Example Pte Ltd",
    "client_address": "1 Example Avenue\nSingapore 654321",
    "client_uen": "201912345K",
    "effective_date": AGREEMENT,
    "signing_date": AGREEMENT,
    "client_signatory_name": "Alex Tan",
    "client_signatory_title": "CEO",
}


def document_text(docx_bytes: bytes) -> list[str]:
    document = Document(BytesIO(docx_bytes))
    lines = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            lines.extend(cell.text for cell in row.cells)
    return lines


def render(profile_key: str, overrides: dict[str, object]) -> bytes:
    profile = PROFILES_BY_KEY[profile_key]
    prepared = prepare_template((TEMPLATES_DIR / profile.template).read_bytes(), ())
    values = {name: spec.default for name, spec in profile.fields.items()} | overrides
    context, errors = build_single_context(profile_settings(profile, prepared.fields), values)
    assert not errors
    return render_contract_docx(prepared, context, post_processor_for(profile.template))


@pytest.mark.parametrize(
    ("profile_key", "values"),
    [("cfs-reb", CFS_VALUES), ("loa", LOA_VALUES), ("service-agreement", SERVICE_AGREEMENT_VALUES)],
)
def test_output_matches_the_original_generator(profile_key: str, values: dict[str, object]) -> None:
    expected = (GOLDEN / f"{profile_key}.txt").read_text(encoding="utf-8").removesuffix("\n").split("\n")
    # Multi-line cells were joined with newlines when captured; compare the same way.
    assert "\n".join(document_text(render(profile_key, values))).split("\n") == expected


def test_cfs_sections_keep_their_clauses_together() -> None:
    paragraphs = Document(BytesIO(render("cfs-reb", CFS_VALUES))).paragraphs
    text = [" ".join(paragraph.text.split()) for paragraph in paragraphs]
    signature_index = text.index("SIGNATURES")
    annex_index = text.index("Annex A – Scope of Services")
    main = [text.index(heading) for heading in CFS_MAIN_SECTION_HEADINGS]
    annex = [text.index(heading) for heading in CFS_ANNEX_SECTION_HEADINGS]

    for starts, end in ((main, signature_index), (annex, len(paragraphs))):
        for start_index, end_index in zip(starts, starts[1:] + [end]):
            meaningful = [index for index in range(start_index, end_index) if text[index]]
            assert meaningful
            assert all(paragraphs[i].paragraph_format.keep_with_next for i in range(start_index, meaningful[-1]))

    assert all(paragraph.paragraph_format.keep_together for paragraph in paragraphs)
    assert all(paragraph.paragraph_format.widow_control for paragraph in paragraphs)
    assert paragraphs[annex_index].paragraph_format.page_break_before is True
    assert not paragraphs[annex_index]._p.xpath(".//w:br[@w:type='page']")
    entire_agreement = text.index("Entire Agreement")
    assert paragraphs[entire_agreement].paragraph_format.page_break_before is True
    assert paragraphs[entire_agreement].paragraph_format.keep_with_next is True


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        (datetime.date(2026, 7, 30), datetime.date(2026, 7, 31)),
        (datetime.date(2026, 7, 31), datetime.date(2026, 7, 31)),
        (datetime.date(2026, 4, 1), datetime.date(2026, 4, 30)),
        (datetime.date(2028, 2, 10), datetime.date(2028, 2, 29)),
    ],
)
def test_end_of_month(selected: datetime.date, expected: datetime.date) -> None:
    assert end_of_month(selected) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(14, "fourteen"), (21, "twenty-one"), (100, "one hundred"), (365, "three hundred and sixty-five"),
     (3500, "three thousand five hundred")],
)
def test_number_to_words(value: int, expected: str) -> None:
    assert number_to_words(value) == expected


def test_money_to_words_rounds_to_whole_dollars_in_title_case() -> None:
    assert money_to_words(3500.0) == "Three Thousand Five Hundred"
    assert money_to_words(59.6) == "Sixty"
