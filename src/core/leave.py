"""Live VMS leave details integration for OnlineLeaveApplicationFacade/getonlineLeave/."""

from datetime import datetime
from typing import Any

import requests

from src.config import (
    VMS_LEAVE_API_TIMEOUT,
    VMS_LEAVE_API_URL,
    VMS_LEAVE_API_VERIFY_SSL,
)
from src.utils.logging import log_error, log_step

# Canonical leave codes and user-query aliases for the 6 supported VMS leave types.
TARGET_LEAVE_TYPES: dict[str, dict[str, Any]] = {
    "COMPOFF": {
        "display": "Comp off",
        "aliases": ("comp off", "comp-off", "compoff", "compensatory off", "compensatory"),
    },
    "CL": {
        "display": "Casual Leave",
        "aliases": ("casual leave", "casual", "cl"),
    },
    "SL": {
        "display": "Sick Leave",
        "aliases": ("sick leave", "sick", "sl", "medical leave"),
    },
    "OL": {
        "display": "Optional Leave",
        "aliases": ("optional leave", "optional holiday", "optional", "ol"),
    },
    "EL": {
        "display": "Emergency Leave",
        "aliases": ("emergency leave", "emergency", "el"),
    },
    "PL": {
        "display": "Privilege Leave",
        "aliases": ("privilege leave", "privilege", "pl"),
        "note": "Eligible after 1 year of service completion.",
    },
}

DEFAULT_LEAVE_ORDER = ("COMPOFF", "CL", "SL", "OL", "EL", "PL")


def is_total_leave_query(question: str) -> bool:
    """Return True when the user asks for an aggregate leave-day total."""
    normalized = " ".join(question.lower().split())
    return any(
        phrase in normalized
        for phrase in (
            "total leave",
            "overall leave",
            "total leave days",
            "how many leave days",
            "all leave days",
        )
    )


def _numeric_value(value: Any) -> float | None:
    """Convert a numeric API value to float without treating missing values as zero."""
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_values(container: Any) -> list[dict[str, Any]]:
    """Extract .NET `$values` lists safely from VMS API payloads."""
    if isinstance(container, list):
        return [item for item in container if isinstance(item, dict)]
    if isinstance(container, dict):
        values = container.get("$values")
        if isinstance(values, list):
            return [item for item in values if isinstance(item, dict)]
    return []


def fetch_online_leave(mi_id: int, user_id: int) -> dict[str, Any]:
    """Fetch live leave configuration, balances, status, and restrictions from VMS."""
    payload = {"MI_Id": mi_id, "User_Id": user_id}
    log_step("LEAVE_API_CALL", mi_id=mi_id, user_id=user_id)
    try:
        response = requests.post(
            VMS_LEAVE_API_URL,
            json=payload,
            timeout=VMS_LEAVE_API_TIMEOUT,
            verify=VMS_LEAVE_API_VERIFY_SSL,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Unexpected non-object response from VMS leave API")
        log_step("LEAVE_API_SUCCESS", status=response.status_code, mi_id=mi_id, user_id=user_id)
        return data
    except Exception as exc:
        log_error("LEAVE_API_ERROR", exc, mi_id=mi_id, user_id=user_id)
        raise


def detect_requested_leave_types(question: str) -> list[str]:
    """Return canonical leave codes mentioned in the user's question, or all 6 if general."""
    normalized = f" {' '.join(question.lower().split())} "
    matched: list[str] = []
    for code in DEFAULT_LEAVE_ORDER:
        aliases = TARGET_LEAVE_TYPES[code]["aliases"]
        if any(f" {alias} " in normalized or alias in normalized and len(alias) > 2 for alias in aliases):
            matched.append(code)
    return matched or list(DEFAULT_LEAVE_ORDER)


def _check_pl_eligibility(online_records: list[dict[str, Any]]) -> str:
    """Check 1-year service completion from hrmE_DOJ when a valid DOJ is present."""
    for rec in online_records:
        doj_raw = rec.get("hrmE_DOJ")
        if not isinstance(doj_raw, str) or doj_raw.startswith("1900-01-01") or doj_raw.startswith("0001-01-01"):
            continue
        try:
            doj = datetime.fromisoformat(doj_raw.split(".")[0])
            days_served = (datetime.now() - doj).days
            if days_served >= 365:
                return f"Eligible (completed 1 year of service; DOJ: {doj.strftime('%d-%b-%Y')})."
            remaining = 365 - days_served
            return f"Not yet eligible (requires 1 year of service completion; {remaining} day(s) remaining from DOJ {doj.strftime('%d-%b-%Y')})."
        except ValueError:
            continue
    return "Eligible only after 1 year of service completion."


def format_leave_details(data: dict[str, Any], question: str) -> str:
    """Format live VMS leave details tailored to what the user asked."""
    requested_codes = detect_requested_leave_types(question)
    leave_master = _extract_values(data.get("leaveName"))
    online_records = [
        rec for rec in _extract_values(data.get("online_leave"))
        if rec.get("hrmdeS_DesignationName") != "Dummy Record"
    ]
    leave_status = _extract_values(data.get("get_leavestatus"))
    restrictions = _extract_values(data.get("leaverestriction"))

    master_by_code: dict[str, dict[str, Any]] = {}
    for item in leave_master:
        code = str(item.get("hrmL_LeaveCode", "")).strip().upper()
        if code:
            master_by_code[code] = item

    balance_by_name: dict[str, dict[str, Any]] = {}
    for rec in online_records:
        name = str(rec.get("hrmL_LeaveName") or rec.get("leave_name") or "").strip().lower()
        if name:
            balance_by_name[name] = rec

    sections: list[str] = ["### Your VMS Leave Details"]
    found_any = False

    for code in requested_codes:
        meta = TARGET_LEAVE_TYPES[code]
        display = meta["display"]
        item = master_by_code.get(code)
        bal = balance_by_name.get(display.lower())
        if not item and not bal:
            continue
        found_any = True

        lines = [f"**{display} ({code})**"]
        if item:
            when_flag = item.get("hrmL_WhenToApplyFlg") or "N/A"
            max_month = item.get("hrmL_MaxLeavesApplyPerMonth")
            no_of_days = item.get("hrmL_NoOfDays")
            lines.append(f"- **When to Apply:** {when_flag}")
            if max_month is not None:
                lines.append(f"- **Max Applications / Month:** {max_month}")
            if no_of_days is not None:
                lines.append(f"- **Configured Days Limit:** {no_of_days}")
        if bal:
            cb = bal.get("hrelS_CBLeaves")
            ob = bal.get("hrelS_OBLeaves")
            total = bal.get("hrelS_TotalLeaves")
            credited = bal.get("hrelS_CreditedLeaves")
            lines.append(
                f"- **Balance:** Closing: {cb if cb is not None else 'N/A'} | "
                f"Opening: {ob if ob is not None else 'N/A'} | "
                f"Credited: {credited if credited is not None else 'N/A'} | "
                f"Total: {total if total is not None else 'N/A'}"
            )
        if code == "PL":
            lines.append(f"- **Eligibility:** {_check_pl_eligibility(_extract_values(data.get('online_leave')))}")

        sections.append("\n".join(lines))

    if is_total_leave_query(question):
        balance_total = 0.0
        configured_total = 0.0
        balance_count = 0
        configured_count = 0
        for code in requested_codes:
            meta = TARGET_LEAVE_TYPES[code]
            item = master_by_code.get(code)
            bal = balance_by_name.get(meta["display"].lower())
            if bal:
                total = _numeric_value(bal.get("hrelS_TotalLeaves"))
                if total is not None:
                    balance_total += total
                    balance_count += 1
            if item:
                configured_days = _numeric_value(item.get("hrmL_NoOfDays"))
                if configured_days is not None:
                    configured_total += configured_days
                    configured_count += 1

        if balance_count:
            sections.append(
                f"**Total Current Leave Balance:** {balance_total:g} day(s) "
                f"across {balance_count} leave type(s)."
            )
        elif configured_count:
            sections.append(
                f"**Total Configured Leave Limit:** {configured_total:g} day(s) "
                f"across {configured_count} leave type(s).\n"
                "This is the sum of configured leave limits, not the currently used or remaining balance."
            )
        else:
            sections.append("**Total Leave:** No numeric leave totals were returned for your account.")

    if not found_any:
        sections.append("No matching leave configuration records were returned for your account.")

    if leave_status:
        sections.append(f"**Leave Applications Found:** {len(leave_status)} record(s) in `get_leavestatus`.")
    if restrictions:
        sections.append(f"**Active Leave Restrictions:** {len(restrictions)} restriction(s) currently apply.")

    return "\n\n".join(sections)
