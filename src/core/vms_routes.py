"""VMS web application route catalog and deterministic deep-linking utilities."""

import re
from typing import NamedTuple

from src.config import VMS_APP_BASE_URL


class VMSRoute(NamedTuple):
    """Metadata representing a canonical VMS application route."""

    key: str
    route_path: str
    display_name: str
    description: str


# Canonical catalog of VMS application routes
VMS_ROUTES: dict[str, VMSRoute] = {
    "ISMDashboard": VMSRoute(
        key="ISMDashboard",
        route_path="ISMDashboard/",
        display_name="ISM Dashboard",
        description="Main Issue Management overview and status dashboard",
    ),
    "ISM_CommonTask": VMSRoute(
        key="ISM_CommonTask",
        route_path="ISM_CommonTask/1",
        display_name="Create Ticket (Common Task)",
        description="Primary page for raising new tickets, bugs, and tasks",
    ),
    "ISM_ComplaintsTaskList": VMSRoute(
        key="ISM_ComplaintsTaskList",
        route_path="ISM_ComplaintsTaskList/1",
        display_name="Complaints Task List",
        description="View and track internal complaints and raised issues",
    ),
    "IVRM_VersionTask_RequestApproval": VMSRoute(
        key="IVRM_VersionTask_RequestApproval",
        route_path="IVRM_VersionTask_RequestApproval/1",
        display_name="Version Task Request Approval",
        description="Submit and approve version-specific features and fixes",
    ),
    "ISM_ClientMaster": VMSRoute(
        key="ISM_ClientMaster",
        route_path="ISM_ClientMaster/1",
        display_name="Client Master",
        description="Manage institutions, schools, and client accounts",
    ),
    "ISM_ProjectMaster": VMSRoute(
        key="ISM_ProjectMaster",
        route_path="ISM_ProjectMaster/1",
        display_name="Project Master",
        description="Configure project definitions and team assignments",
    ),
    "ISM_ModuleMaster": VMSRoute(
        key="ISM_ModuleMaster",
        route_path="ISM_ModuleMaster/1",
        display_name="Module Master",
        description="Configure software modules and feature categories",
    ),
    "ISM_UserRoleAssignment": VMSRoute(
        key="ISM_UserRoleAssignment",
        route_path="ISM_UserRoleAssignment/1",
        display_name="User Role Assignment",
        description="Manage user access permissions and role allocations",
    ),
    "ISM_IssueTracking": VMSRoute(
        key="ISM_IssueTracking",
        route_path="ISM_IssueTracking/1",
        display_name="Issue Tracking",
        description="Track bug lifecycle, severity, and resolution stages",
    ),
    "ISM_TaskReassignment": VMSRoute(
        key="ISM_TaskReassignment",
        route_path="ISM_TaskReassignment/1",
        display_name="Task Reassignment",
        description="Reassign unresolved tickets to alternative assignees",
    ),
    "ISM_Reports": VMSRoute(
        key="ISM_Reports",
        route_path="ISM_Reports/1",
        display_name="Issue Reports",
        description="Generate analytics and ticket resolution summaries",
    ),
    "ISM_TaskCreation": VMSRoute(
        key="ISM_TaskCreation",
        route_path="ISM_TaskCreation/1",
        display_name="ISM Task Creation",
        description="Create and assign a new task in Issue Manager",
    ),
    "ISM_TaskCreationNew": VMSRoute(
        key="ISM_TaskCreationNew",
        route_path="ISM_TaskCreationNew/1",
        display_name="ISM Task Creation (New)",
        description="Updated task creation screen in Issue Manager",
    ),
    "ISM_TaskCreationDept": VMSRoute(
        key="ISM_TaskCreationDept",
        route_path="ISM_TaskCreationDept/1",
        display_name="ISM Task Creation (Department Wise)",
        description="Create and assign department-wise tasks",
    ),
    "ISM_Interaction": VMSRoute(
        key="ISM_Interaction",
        route_path="ISM_Interaction/1",
        display_name="ISM Interaction",
        description="Log and track task interactions and follow-ups",
    ),
    "ISM_DailyReportGeneration": VMSRoute(
        key="ISM_DailyReportGeneration",
        route_path="ISM_DailyReportGeneration/1",
        display_name="Daily Report Generation",
        description="Submit your daily work report",
    ),
    "ISM_DailyReportApprovalMD": VMSRoute(
        key="ISM_DailyReportApprovalMD",
        route_path="ISM_DailyReportApprovalMD/1",
        display_name="Daily Report Approval (MD)",
        description="Approve submitted daily reports",
    ),
    "NocCreation": VMSRoute(
        key="NocCreation",
        route_path="NocCreation/1",
        display_name="Tenant NOC Creation",
        description="Generate a No Objection Certificate for tenants",
    ),
    "TenantElectricalAndWaterBillNew": VMSRoute(
        key="TenantElectricalAndWaterBillNew",
        route_path="TenantElectricalAndWaterBillNew/1",
        display_name="Tenant Electrical & Water Bill",
        description="Generate tenant electricity and water utility bills",
    ),
    "ChcekClearenceDate": VMSRoute(
        key="ChcekClearenceDate",
        route_path="ChcekClearenceDate/1",
        display_name="Cheque Clearance Date",
        description="View cheque clearance dates and bank status",
    ),
    "Vapstech_AIConversation": VMSRoute(
        key="Vapstech_AIConversation",
        route_path="Vapstech_AIConversation/729",
        display_name="AI Chatbot Analytics",
        description="View AI chatbot conversation analytics and resolution rates",
    ),
}


def get_vms_url(route_key: str) -> str:
    """
    Build canonical absolute URL for a known route key.

    Args:
        route_key: The route identifier (e.g. 'ISMDashboard' or 'ISM_CommonTask')

    Returns:
        Full URL string (e.g. 'https://vms.vapstech.com/#/app/ISM_CommonTask/1')
    """
    base = VMS_APP_BASE_URL.rstrip("/")
    if route_key in VMS_ROUTES:
        return f"{base}/{VMS_ROUTES[route_key].route_path}"
    # Fallback to route_key if not in catalog
    clean_route = route_key.strip("/").lstrip("#").lstrip("/").lstrip("app/")
    return f"{base}/{clean_route}"


# Precompiled patterns to catch relative paths and placeholders from raw PDF text or LLM output
# Matches patterns like:
#   `(/ISM_CommonTask/:pageId)`
#   `/ISM_CommonTask/:pageId`
#   `(/ISM_CommonTask/)`
#   `/ISM_CommonTask/`
#   `(/ISMDashboard/)`
#   `/ISMDashboard`
RELATIVE_ROUTE_REGEX = re.compile(
    r"`?/?(?P<route>ISM_[a-zA-Z0-9_]+|IVRM_[a-zA-Z0-9_]+|ISMDashboard)(?:/:(?:pageId|id))?(?:/\d+)?/?`?",
    re.IGNORECASE,
)


def normalize_vms_links_in_text(text: str) -> str:
    """
    Scan response text and convert raw relative route strings and placeholders
    into verified, clickable markdown links.

    Examples:
        `/ISM_CommonTask/:pageId` -> `[Open Create Ticket in VMS](https://vms.vapstech.com/#/app/ISM_CommonTask/1)`
        `[Link](/ISM_CommonTask/:pageId)` -> `[Link](https://vms.vapstech.com/#/app/ISM_CommonTask/1)`

    Args:
        text: Raw response string from LLM or cache

    Returns:
        Response string with verified deep links
    """
    if not text:
        return ""

    # 1. First fix any existing markdown links with relative paths: [Text](/Route...)
    def _fix_markdown_link(match: re.Match) -> str:
        label = match.group(1)
        target = match.group(2).strip()
        for key in VMS_ROUTES:
            if key.lower() in target.lower():
                return f"[{label}]({get_vms_url(key)})"
        return match.group(0)

    text = re.sub(r"\[([^\]]+)\]\((/(?:ISM|IVRM|ISMDashboard|NocCreation|Tenant|Chcek|Vapstech)[^)]*)\)", _fix_markdown_link, text)

    # 2. Fix standalone relative paths and table columns (e.g. `/ISM_CommonTask/:pageId`)
    for key, route_meta in VMS_ROUTES.items():
        canonical_url = get_vms_url(key)
        display = route_meta.display_name

        # Match table cell format: | `/ISM_CommonTask/:pageId` | or `/ISM_CommonTask/:pageId`
        # Pattern covers `:pageId`, `/:pageId`, `/1`, trailing slashes, and backticks
        pattern = re.compile(
            rf"`?/{key}(?:/:(?:pageId|id))?(?:/\d+)?/?`?",
            re.IGNORECASE,
        )

        def _replace_with_link(m: re.Match) -> str:
            # Check if this match is already inside an existing markdown link target `](...)`
            start = m.start()
            if start >= 2 and text[start - 1] == "(" and text[start - 2] == "]":
                return canonical_url
            return f"[{display}]({canonical_url})"

        text = pattern.sub(_replace_with_link, text)

    return text

