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
                "Contracts/pages/CFS_Generator.py",
                "CFS Contract Generator",
                ":material/description:",
                "Contract for Service documents for vehicle rebalancing contractors, one at a time or in bulk.",
            ),
            WorkspacePage(
                "Contracts/pages/Bulk_Template_Generator.py",
                "Bulk Template Generator",
                ":material/library_books:",
                "Fill any template with {{ placeholders }} from a spreadsheet and download a ZIP of PDFs.",
                url_path="bulk-template-generator",
            ),
            WorkspacePage(
                "Contracts/pages/LOA_Generator.py",
                "Letter of Appointment",
                ":material/assignment:",
                "GB Helios Letter of Appointment from the Word template.",
            ),
            WorkspacePage(
                "Contracts/pages/Service_Agreement_Generator.py",
                "Service Agreement",
                ":material/handshake:",
                "AMS Permanent Placement Service Agreement for clients.",
            ),
        ],
    ),
    WorkspaceSection(
        "QuickHR",
        ":material/badge:",
        "Quick, everyday HR tools.",
        [
            WorkspacePage(
                "QuickHR/Overview.py",
                "QuickHR",
                ":material/badge:",
                "Everyday HR tools are on the way.",
                url_path="quickhr",
                coming_soon=True,
            ),
        ],
    ),
]


def all_pages() -> list[WorkspacePage]:
    return [HOME_PAGE, *(page for section in SECTIONS for page in section.pages)]
