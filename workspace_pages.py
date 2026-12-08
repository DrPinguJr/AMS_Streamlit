"""Single registry of workspace pages, shared by app.py navigation and the Home page.

To add a tool, add a WorkspacePage to the right section below.
Archived tools live under archive/ and are not registered here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkspacePage:
    path: str
    title: str
    icon: str
    description: str = ""
    url_path: str | None = None
    coming_soon: bool = False


@dataclass(frozen=True)
class WorkspaceSection:
    name: str
    icon: str
    description: str
    pages: list[WorkspacePage]


HOME_PAGE = WorkspacePage("Home.py", "Home", ":material/home:")

SECTIONS: list[WorkspaceSection] = [
    WorkspaceSection(
        "Contracts",
        ":material/contract:",
        "Fill AMS Word templates and download ready-to-sign DOCX or PDF contracts.",
        [
            WorkspacePage(
                "Contracts/pages/Contract_Generator.py",
                "Contracts",
                ":material/contract_edit:",
                "Every AMS contract in one place: one person or a whole list, as PDF or Word.",
                url_path="contracts",
            ),
        ],
    ),
    WorkspaceSection(
        "QuickHR",
        ":material/badge:",
        "Quick, everyday HR tools.",
        [
            WorkspacePage(
                "QuickHR/pages/Roster_Importer.py",
                "Roster Importer",
                ":material/calendar_month:",
                "Upload the GBTB roster and put the shifts into QuickHR with one button.",
                url_path="roster-importer",
            ),
            WorkspacePage(
                "QuickHR/pages/Roster_Importer_Advanced.py",
                "Roster Importer (advanced)",
                ":material/tune:",
                "Full review: filters, aliases, date rules, read-only validation and checkpoints.",
                url_path="roster-importer-advanced",
            ),
        ],
    ),
]


def all_pages() -> list[WorkspacePage]:
    return [HOME_PAGE, *(page for section in SECTIONS for page in section.pages)]
