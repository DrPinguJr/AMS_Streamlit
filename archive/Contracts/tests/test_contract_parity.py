"""The unified Contracts page must produce the same text as the dedicated generators it replaced."""

from __future__ import annotations

import datetime
from io import BytesIO

from docx import Document

from Contracts.document_profiles import PROFILES_BY_KEY, profile_settings
from Contracts.generators.cfs_generator import build_contract_context, format_contract_date, generate_cfs_docx
from Contracts.generators.dynamic_generator import (
    TEMPLATES_DIR,
    build_single_context,
    post_processor_for,
    render_single_contract,
)
from Contracts.generators.loa_generator import generate_loa_docx
from Contracts.generators.service_agreement_generator import generate_service_agreement_docx
from Contracts.shared.template_lint import prepare_template


AGREEMENT = datetime.date(2026, 7, 1)
START = datetime.date(2026, 7, 6)
END = datetime.date(2026, 7, 31)


def document_text(docx_bytes: bytes) -> list[str]:
    document = Document(BytesIO(docx_bytes))
    lines = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            lines.extend(cell.text for cell in row.cells)
    return lines


def unified_docx(profile_key: str, values: dict[str, object]) -> bytes:
    profile = PROFILES_BY_KEY[profile_key]
    prepared = prepare_template((TEMPLATES_DIR / profile.template).read_bytes(), ())
    settings = profile_settings(profile, prepared.fields)
    context, errors = build_single_context(settings, values)
    assert not errors
    return render_single_contract(prepared, context, post_processor_for(profile.template), output_format="docx")


def test_cfs_reb_matches_the_cfs_generator() -> None:
    legacy = generate_cfs_docx(
        build_contract_context(
            AGREEMENT,
            "tan ah kow",
            "s1234567a",
            "Blk 1 Example Road #01-01\nSingapore 123456",
            START,
            END,
            datetime.time(14, 0),
            datetime.time(17, 0),
            20.0,
        )
    ).getvalue()
    unified = unified_docx(
        "cfs-reb",
        {
            "contractor_name": "tan ah kow",
            "nric": "s1234567a",
            "residential_address": "Blk 1 Example Road #01-01\nSingapore 123456",
            "agreement_date": AGREEMENT,
            "start_date": START,
            "end_date": END,
            "service_start_time": datetime.time(14, 0),
            "service_end_time": datetime.time(17, 0),
            "service_fee": 20.0,
        },
    )
    assert document_text(unified) == document_text(legacy)


def test_letter_of_appointment_matches_the_loa_generator() -> None:
    profile = PROFILES_BY_KEY["loa"]
    values: dict[str, object] = {name: spec.default for name, spec in profile.fields.items()}
    values.update(
        letter_date=AGREEMENT,
        commencement_date=START,
        employee_name="Jane Lim",
        nric_fin="s7654321b",
        address_line_1="10 Example Street",
        address_line_2="",
        salutation_name="Ms Lim",
        job_title="HR Executive",
        department="Human Resources",
        supervisor_job_title="HR Manager",
        basic_salary=3500.0,
        signatory_name="Lance",
        signatory_job_title="Director",
        appendix_job_title="HR Executive",
        job_duty_1="Recruitment",
        job_duty_2="Payroll",
        **{f"job_duty_{number}": "" for number in range(3, 8)},
    )
    legacy_data = {
        **values,
        "letter_date": format_contract_date(AGREEMENT),
        "commencement_date": format_contract_date(START),
        "nric_fin": "S7654321B",
        "basic_salary_words": "",
        "mobile_allowance_words": "",
    }
    legacy, _ = generate_loa_docx(legacy_data)
    assert document_text(unified_docx("loa", values)) == document_text(legacy)


def test_service_agreement_matches_the_service_agreement_generator() -> None:
    profile = PROFILES_BY_KEY["service-agreement"]
    values: dict[str, object] = {name: spec.default for name, spec in profile.fields.items()}
    values.update(
        client_name="Example Pte Ltd",
        client_address="1 Example Avenue\nSingapore 654321",
        client_uen="201912345K",
        effective_date=AGREEMENT,
        signing_date=AGREEMENT,
        client_signatory_name="Alex Tan",
        client_signatory_title="CEO",
    )
    legacy_data = {
        **values,
        "effective_date": format_contract_date(AGREEMENT),
        "signing_date": format_contract_date(AGREEMENT),
    }
    legacy, _ = generate_service_agreement_docx(legacy_data)
    assert document_text(unified_docx("service-agreement", values)) == document_text(legacy)
