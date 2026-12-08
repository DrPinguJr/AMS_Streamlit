"""How each library template is presented on the Contracts page.

A profile gives a template friendly labels, sections, defaults, and says which
fields change per person in a bulk run. Templates without a profile (including
uploaded ones) fall back to the field types guessed by ``dynamic_generator``.

Field order here is the order fields appear on the page.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, replace
from typing import Iterable

from Contracts.generators.dynamic_generator import (
    TYPE_DATE,
    TYPE_MONEY,
    TYPE_NUMBER,
    TYPE_TEXT,
    TYPE_TIME,
    TYPE_UPPER,
    FieldSetting,
    default_settings,
)
from Contracts.shared.template_lint import TemplateField


@dataclass(frozen=True)
class FieldSpec:
    label: str
    section: str
    field_type: str = TYPE_TEXT
    per_person: bool = False
    default: object = None
    required: bool = True
    multiline: bool = False


@dataclass(frozen=True)
class DocumentProfile:
    key: str
    template: str  # path relative to Contracts/templates
    title: str
    description: str
    icon: str
    person: str  # singular noun for one row: contractor, employee, client
    filename_pattern: str
    fields: dict[str, FieldSpec] = field(default_factory=dict)

    @property
    def people(self) -> str:
        return f"{self.person}s"


def _contract_for_service_fields(include_service_hours: bool) -> dict[str, FieldSpec]:
    fields = {
        "contractor_name": FieldSpec("Full Name", "Contractor", TYPE_UPPER, per_person=True),
        "nric": FieldSpec("NRIC", "Contractor", TYPE_UPPER, per_person=True),
        "residential_address": FieldSpec("Residential Address", "Contractor", per_person=True, multiline=True),
        "agreement_date": FieldSpec("Agreement Date", "Contract Terms", TYPE_DATE),
        "start_date": FieldSpec("Service Start Date", "Contract Terms", TYPE_DATE),
        "end_date": FieldSpec("Service End Date", "Contract Terms", TYPE_DATE),
    }
    if include_service_hours:
        fields["service_start_time"] = FieldSpec(
            "Service Start Time", "Contract Terms", TYPE_TIME, default=datetime.time(14, 0)
        )
        fields["service_end_time"] = FieldSpec(
            "Service End Time", "Contract Terms", TYPE_TIME, default=datetime.time(17, 0)
        )
    fields["service_fee"] = FieldSpec(
        "Service Fee Per Completed Job (SGD)", "Contract Terms", TYPE_MONEY, default=20.0
    )
    return fields


PROFILES: list[DocumentProfile] = [
    DocumentProfile(
        key="cfs-reb",
        template="CFS/AMS - CFS - REB - Template.docx",
        title="CFS · REB",
        description="Contract for Service for vehicle rebalancing contractors, with service hours.",
        icon=":material/description:",
        person="contractor",
        filename_pattern="AMS - CFS - REB - {{ Full Name }}",
        fields=_contract_for_service_fields(include_service_hours=True),
    ),
    DocumentProfile(
        key="cfs-gbtb",
        template="CFS/AMS - CFS - GBTB - Template.docx",
        title="CFS · GBTB",
        description="Contract for Service for GBTB contractors.",
        icon=":material/description:",
        person="contractor",
        filename_pattern="AMS - CFS - GBTB - {{ Full Name }}",
        fields=_contract_for_service_fields(include_service_hours=False),
    ),
    DocumentProfile(
        key="cos-gbtb",
        template="COS/AMS - COS - GBTB - Template.docx",
        title="COS · GBTB",
        description="Contract of Service (employment) for GBTB staff, paid hourly.",
        icon=":material/badge:",
        person="employee",
        filename_pattern="AMS - COS - GBTB - {{ Full Name }}",
        fields={
            "employee_name": FieldSpec("Full Name", "Employee", TYPE_UPPER, per_person=True),
            "nric": FieldSpec("NRIC", "Employee", TYPE_UPPER, per_person=True),
            "residential_address": FieldSpec("Residential Address", "Employee", per_person=True, multiline=True),
            "agreement_date": FieldSpec("Agreement Date", "Contract Terms", TYPE_DATE),
            "start_date": FieldSpec("Start Date", "Contract Terms", TYPE_DATE),
            "end_date": FieldSpec("End Date", "Contract Terms", TYPE_DATE),
            "hourly_rate": FieldSpec("Hourly Rate (SGD)", "Contract Terms", TYPE_MONEY),
        },
    ),
    DocumentProfile(
        key="loa",
        template="LOA/gbh_loa_template.docx",
        title="Letter of Appointment",
        description="GB Helios Letter of Appointment for a new hire.",
        icon=":material/assignment:",
        person="employee",
        filename_pattern="GBH Letter of Appointment - {{ Employee Name }}",
        fields={
            "employee_name": FieldSpec("Employee Name", "Employee", per_person=True),
            "nric_fin": FieldSpec("NRIC / FIN", "Employee", TYPE_UPPER, per_person=True),
            "address_line_1": FieldSpec("Address Line 1", "Employee", per_person=True),
            "address_line_2": FieldSpec("Address Line 2", "Employee", per_person=True, required=False),
            "salutation_name": FieldSpec("Salutation Name", "Employee", per_person=True),
            "letter_date": FieldSpec("Letter Date", "Appointment", TYPE_DATE),
            "job_title": FieldSpec("Job Title", "Appointment", per_person=True),
            "department": FieldSpec("Department", "Appointment", per_person=True),
            "commencement_date": FieldSpec("Commencement Date", "Appointment", TYPE_DATE, per_person=True),
            "supervisor_job_title": FieldSpec("Supervisor Job Title", "Appointment", per_person=True),
            "entity": FieldSpec("Entity", "Appointment", default="GB Helios Pte Ltd"),
            "basic_salary": FieldSpec("Basic Salary (SGD)", "Remuneration", TYPE_MONEY, per_person=True),
            "mobile_allowance": FieldSpec("Mobile Allowance (SGD)", "Remuneration", TYPE_MONEY, default=60.0),
            "flexi_career_category": FieldSpec("Flexi Career Category", "Remuneration", default="Executive"),
            "flexi_amount": FieldSpec("Flexi Amount", "Remuneration", default="S$800"),
            "probation_period": FieldSpec("Probation Period", "Terms", default="six (6) months"),
            "probation_notice_period": FieldSpec("Probation Notice Period", "Terms", default="two (2) weeks"),
            "confirmed_notice_period": FieldSpec("Confirmed Notice Period", "Terms", default="one (1) month"),
            "primary_location": FieldSpec(
                "Primary Location", "Terms", default="47 Scotts Road #12-01/02 Goldbell Towers Singapore 228233"
            ),
            "weekday_hours": FieldSpec("Weekday Hours", "Terms", default="8:30 am to 5:30 pm"),
            "saturday_status": FieldSpec("Saturday Status", "Terms", default="Off Day"),
            "sunday_status": FieldSpec("Sunday Status", "Terms", default="Rest Day"),
            "lunch_time": FieldSpec("Lunch Time", "Terms", default="12:30 pm to 1:15 pm"),
            "annual_leave_category": FieldSpec(
                "Annual Leave Category", "Annual Leave", default="Executive/Senior Executive"
            ),
            "annual_leave_1_to_lt5": FieldSpec(
                "1 to less than 5 years", "Annual Leave", default="14 working days", required=False
            ),
            "annual_leave_5_to_lt10": FieldSpec(
                "5 to less than 10 years", "Annual Leave", default="16 working days", required=False
            ),
            "annual_leave_10_to_lt15": FieldSpec(
                "10 to less than 15 years", "Annual Leave", default="17 working days", required=False
            ),
            "annual_leave_15_to_lt20": FieldSpec(
                "15 to less than 20 years", "Annual Leave", default="18 working days", required=False
            ),
            "annual_leave_20_plus": FieldSpec(
                "20 years and above", "Annual Leave", default="19 working days", required=False
            ),
            "signatory_name": FieldSpec("Signatory Name", "Signatory and Appendix"),
            "signatory_job_title": FieldSpec("Signatory Job Title", "Signatory and Appendix"),
            "signatory_company": FieldSpec("Signatory Company", "Signatory and Appendix", default="GB Helios Pte Ltd"),
            "appendix_job_title": FieldSpec("Appendix Job Title", "Signatory and Appendix", per_person=True),
            "working_days_hours": FieldSpec(
                "Working Days / Hours",
                "Signatory and Appendix",
                default="5 days, Monday to Friday: 8:30 am to 5:30 pm",
            ),
            **{
                f"job_duty_{number}": FieldSpec(
                    f"Job Duty {number}", "Job Duties", per_person=True, required=number == 1
                )
                for number in range(1, 8)
            },
        },
    ),
    DocumentProfile(
        key="service-agreement",
        template="Service_Agreement/permanent_placement_service_agreement_template.docx",
        title="Service Agreement",
        description="AMS Permanent Placement Service Agreement for a client.",
        icon=":material/handshake:",
        person="client",
        filename_pattern="AMS Service Agreement - {{ Client Name }}",
        fields={
            "client_name": FieldSpec("Client Name", "Client", per_person=True),
            "client_address": FieldSpec("Client Address", "Client", per_person=True, multiline=True),
            "client_uen": FieldSpec("Client UEN", "Client", TYPE_UPPER, per_person=True),
            "effective_date": FieldSpec("Effective Date", "Client", TYPE_DATE),
            "signing_date": FieldSpec("Signing Date", "Client", TYPE_DATE),
            "payment_terms_days": FieldSpec("Payment Terms (days)", "Terms", TYPE_NUMBER, default=14),
            "candidate_protection_months": FieldSpec(
                "Candidate Protection (months)", "Terms", TYPE_NUMBER, default=12
            ),
            "replacement_request_days": FieldSpec("Replacement Request (days)", "Terms", TYPE_NUMBER, default=7),
            "replacement_search_months": FieldSpec("Replacement Search (months)", "Terms", TYPE_NUMBER, default=3),
            "termination_notice_days": FieldSpec("Termination Notice (days)", "Terms", TYPE_NUMBER, default=30),
            "post_termination_months": FieldSpec("Post-Termination (months)", "Terms", TYPE_NUMBER, default=12),
            **{
                f"fee_band_{band}_{part}": FieldSpec(f"Band {band} · {title}", "Placement Fee Bands", default=default)
                for band, defaults in enumerate(
                    [
                        ("Up to S$3,000", "One month salary", "30 days"),
                        ("S$3,001 to S$6,000", "One month salary", "60 days"),
                        ("S$6,001 to S$10,000", "One month salary", "90 days"),
                        ("Above S$10,000", "One month salary", "90 days"),
                    ],
                    start=1,
                )
                for (part, title), default in zip(
                    [("salary", "Monthly Salary"), ("fee", "Placement Fee"), ("guarantee", "Guarantee")], defaults
                )
            },
            "agency_signatory_name": FieldSpec("Agency Signatory Name", "Signatories", default="Lance"),
            "agency_signatory_title": FieldSpec("Agency Signatory Title", "Signatories", default="Director"),
            "client_signatory_name": FieldSpec("Client Signatory Name", "Signatories", per_person=True),
            "client_signatory_title": FieldSpec("Client Signatory Title", "Signatories", per_person=True),
        },
    ),
]

PROFILES_BY_KEY = {profile.key: profile for profile in PROFILES}
PROFILES_BY_TEMPLATE = {profile.template: profile for profile in PROFILES}


def profile_settings(profile: DocumentProfile, template_fields: Iterable[TemplateField]) -> list[FieldSetting]:
    """Field settings in profile order; fields the profile doesn't know keep their guessed settings."""
    inferred = {setting.name: setting for setting in default_settings(template_fields)}
    settings = [
        FieldSetting(
            name=name,
            label=spec.label,
            field_type=spec.field_type,
            shared=not spec.per_person,
            required=spec.required,
        )
        for name, spec in profile.fields.items()
        if name in inferred
    ]
    for name, setting in inferred.items():
        if name in profile.fields:
            continue
        if setting.derived_from in profile.fields:
            setting = replace(setting, field_type=profile.fields[setting.derived_from].field_type)
        settings.append(setting)
    return settings
