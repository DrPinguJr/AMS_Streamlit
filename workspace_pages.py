"""Single registry of workspace pages, shared by app.py navigation and the Home page.

To add a tool, add a WorkspacePage to the right section below.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkspacePage:
    path: str
    title: str
    icon: str
    url_path: str | None = None


HOME_PAGE = WorkspacePage("Home.py", "Home", ":material/home:")

SECTIONS: dict[str, list[WorkspacePage]] = {
    "Lance": [
        WorkspacePage("Lance/Tender/Tender.py", "TenderBoard", ":material/search:"),
        WorkspacePage("Lance/Sesami/Sesami.py", "Sesami", ":material/business_center:"),
        WorkspacePage("Lance/Recruitment_Tracker.py", "Recruitment Tracker", ":material/groups:"),
        WorkspacePage("Lance/Converter/Converter.py", "Converter", ":material/transform:"),
        WorkspacePage("Lance/whatsapp/WhatsApp.py", "WhatsApp Monitor", ":material/chat:"),
    ],
    "Flexar": [
        WorkspacePage(
            "Flexar/BlueSG/pages/create_optimised_vehicle_routes_page.py",
            "Vehicle Route Optimiser",
            ":material/route:",
        ),
        WorkspacePage(
            "Flexar/BlueSG/pages/hourly_route_optimiser_page.py",
            "Hourly Route Optimiser",
            ":material/schedule:",
            url_path="hourly-route-optimiser",
        ),
        WorkspacePage(
            "Flexar/BlueSG/pages/review_map_and_manually_adjust_route_assignments_page.py",
            "Route Planner",
            ":material/map:",
        ),
        WorkspacePage(
            "Flexar/whatsapp_request_processor/app.py",
            "WhatsApp Request Processor",
            ":material/forum:",
            url_path="whatsapp-request-processor",
        ),
    ],
    "Contracts": [
        WorkspacePage("Contracts/pages/CFS_Generator.py", "CFS Contract Generator", ":material/description:"),
        WorkspacePage("Contracts/pages/LOA_Generator.py", "Letter of Appointment", ":material/assignment:"),
        WorkspacePage("Contracts/pages/Service_Agreement_Generator.py", "Service Agreement", ":material/contract:"),
        WorkspacePage(
            "Contracts/pages/Bulk_Template_Generator.py",
            "Bulk Template Generator",
            ":material/library_books:",
            url_path="bulk-template-generator",
        ),
    ],
    "HR": [
        WorkspacePage(
            "Lance/HRIQ_Report_Tool/app.py",
            "HRIQ Report Tool",
            ":material/analytics:",
            url_path="hriq-report-tool",
        ),
        WorkspacePage("HR/RDL/app.py", "RDL Management Studio", ":material/edit_document:"),
    ],
}


def all_pages() -> list[WorkspacePage]:
    return [HOME_PAGE, *(page for pages in SECTIONS.values() for page in pages)]
