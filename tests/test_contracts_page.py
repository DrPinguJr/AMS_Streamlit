from __future__ import annotations

import datetime
import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from streamlit.testing.v1 import AppTest

from Contracts.document_profiles import PROFILES
from Contracts.generators.dynamic_generator import TEMPLATES_DIR
from Contracts.shared.formatting import end_of_month


PAGE = str(Path(__file__).resolve().parents[1] / "Contracts" / "pages" / "Contract_Generator.py")


def open_page(doc: str | None = None) -> AppTest:
    app = AppTest.from_file(PAGE, default_timeout=60)
    if doc:
        app.query_params["doc"] = doc
    return app.run()


def widget(widgets, label: str):
    return next(item for item in widgets if item.label in {label, f"{label} (optional)"})


def rows_key(profile_key: str) -> str:
    """Session key of the people table, as Contract_Generator.py builds it."""
    profile = next(p for p in PROFILES if p.key == profile_key)
    template_id = hashlib.sha1((TEMPLATES_DIR / profile.template).read_bytes()).hexdigest()[:12]
    return f"contracts_{profile_key}_{template_id}_rows_paste"


@pytest.mark.parametrize("profile", PROFILES, ids=[profile.key for profile in PROFILES])
def test_every_document_loads_for_one_person_and_many(profile) -> None:
    app = open_page(profile.key)
    assert not app.exception
    assert app.session_state["contracts_doc"] == profile.key
    app.segmented_control(key="contracts_mode").set_value("many").run()
    assert not app.exception
    assert len(app.dataframe) == 1


def test_upload_option_asks_for_a_template() -> None:
    app = open_page("upload")
    assert not app.exception
    assert app.get("file_uploader")


def test_cfs_end_date_defaults_to_month_end_and_keeps_a_manual_choice() -> None:
    app = open_page("cfs-reb")
    expected_default = end_of_month(datetime.date.today())
    assert widget(app.date_input, "Service End Date").value == expected_default

    manual = expected_default - datetime.timedelta(days=1)
    widget(app.date_input, "Service End Date").set_value(manual).run()
    widget(app.date_input, "Service Start Date").set_value(manual - datetime.timedelta(days=3)).run()
    assert widget(app.date_input, "Service End Date").value == manual


def test_end_date_before_start_date_blocks_creation() -> None:
    app = open_page("cfs-reb")
    start = widget(app.date_input, "Service Start Date").value
    widget(app.date_input, "Service End Date").set_value(start - datetime.timedelta(days=1)).run()
    assert any("cannot be earlier than" in error.value for error in app.error)
    assert app.button[0].disabled


def test_one_service_agreement_as_word(monkeypatch) -> None:
    app = open_page("service-agreement")
    app.segmented_control(key="contracts_output_format").set_value("docx").run()
    for label, value in {
        "Client Name": "Example Pte Ltd",
        "Client UEN": "201912345k",
        "Client Signatory Name": "Alex Tan",
        "Client Signatory Title": "CEO",
    }.items():
        widget(app.text_input, label).set_value(value).run()
    widget(app.text_area, "Client Address").set_value("1 Example Avenue").run()
    assert not app.error, [error.value for error in app.error]

    app.button[0].click().run()
    assert not app.exception
    (generated,) = app.session_state["contracts_result"]["batch"].files
    assert generated.name == "AMS Service Agreement - Example Pte Ltd.docx"
    # One document downloads directly: no ZIP and no ZIP switch.
    assert not app.toggle
    (download,) = app.get("download_button")
    assert download.proto.label == generated.name
    text = "\n".join(paragraph.text for paragraph in Document(BytesIO(generated.data)).paragraphs)
    assert "201912345K" in text
    assert "fourteen" in text  # payment terms in words, filled automatically


def many_contractors(*people: dict[str, str]) -> AppTest:
    app = open_page("cfs-gbtb")
    app.segmented_control(key="contracts_mode").set_value("many").run()
    app.segmented_control(key="contracts_output_format").set_value("docx").run()
    # Fill rows through session state, as a paste into the table would.
    app.session_state[rows_key("cfs-gbtb")] = {
        "edited_rows": dict(enumerate(people)),
        "added_rows": [],
        "deleted_rows": [],
    }
    app.run()
    app.button[0].click().run()
    assert not app.exception
    return app


def result_downloads(app: AppTest) -> list[str]:
    return [button.proto.label for button in app.get("download_button") if button.proto.label != "Blank spreadsheet"]


TAN = {"Full Name": "Tan Ah Kow", "NRIC": "S1234567A", "Residential Address": "Blk 1"}
LIM = {"Full Name": "Lim Bee Hoon", "NRIC": "S7654321B", "Residential Address": "Blk 2"}


def test_many_contractors_download_as_one_zip_by_default() -> None:
    app = many_contractors(TAN, LIM)
    assert app.toggle(key="contracts_as_zip").value is True
    assert result_downloads(app) == ["Download 2 documents (ZIP)"]
    with ZipFile(BytesIO(app.session_state["contracts_result"]["batch"].zip_bytes())) as archive:
        assert sorted(archive.namelist()) == [
            "AMS - CFS - GBTB - LIM BEE HOON.docx",
            "AMS - CFS - GBTB - TAN AH KOW.docx",
        ]


def test_zip_can_be_switched_off_for_separate_downloads() -> None:
    app = many_contractors(TAN, LIM)
    app.toggle(key="contracts_as_zip").set_value(False).run()
    assert result_downloads(app) == [
        "AMS - CFS - GBTB - TAN AH KOW.docx",
        "AMS - CFS - GBTB - LIM BEE HOON.docx",
    ]


def test_a_single_row_in_bulk_downloads_directly_without_zip() -> None:
    app = many_contractors(TAN)
    assert not app.toggle
    assert result_downloads(app) == ["AMS - CFS - GBTB - TAN AH KOW.docx"]
