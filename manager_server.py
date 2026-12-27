"""An MCP server with the manager's tools for repair cases.

It can list cases and move them forward, but it can never approve one.
Approval only happens through the manager's buttons.
"""

from contextlib import closing

from mcp.server.mcpserver import MCPServer
from datetime import datetime
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")

from database import DATABASE_FILE, connect, create_tables, find_cases, due_cases, get_case, get_history, get_notes
from statuses import ALLOWED_MOVES

mcp = MCPServer(
    name="repairs-manager",
    instructions="Repair cases for the manager of a small building",
)

def _summary(case):
    """Return the parts of a case the manager needs in a list."""
    return {
        "case_id": case["case_id"],
        "apartment": case["apartment"],
        "source": case["source"],
        "problem": case["problem_code"],
        "urgency": case["urgency"],
        "status": case["status"],
        "description": case["description"],
        "correct_by": case["correct_by"],
        "reported_at": case["created_at"],
    }

@mcp.tool()
def list_cases(status: str = "") -> dict:
    """List repair cases, emergencies first, then the oldest.

    Use this to see everything, or only the cases with one status, such
    as those waiting for the manager's approval.

    Args:
        status: Only list cases with this status: new, needs_details,
            needs_review, awaiting_approval, approved, scheduled, fixed
            or closed. Leave it blank for all of them.

    Returns:
        A dict with a "status" of "success", the "count" and the "cases".
        If the status doesn't exist, "invalid" and "valid_statuses".
    """
    cleaned_status = status.strip().lower().replace(" ", "_")
    if cleaned_status and cleaned_status not in ALLOWED_MOVES:
        return {"status": "invalid", "valid_statuses": list(ALLOWED_MOVES)}
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = find_cases(connection, cleaned_status or None)
    cases = [_summary(case) for case in rows]
    return {"status": "success", "count": len(cases), "cases": cases}

@mcp.tool()
def list_due_cases(days_ahead: int = 3) -> dict:
    """List open cases whose deadline is close or already missed.

    Use this when the manager asks what is due, late or most pressing.
    Cases without a deadline are not included.

    Args:
        days_ahead: How many days ahead to look, from 0 to 365. Late
            cases are always included.

    Returns:
        A dict with a "status" of "success", "today", the "count" and
        the "cases", the earliest deadline first, each with its
        "next_deadline" and whether it is "overdue". If days_ahead is
        out of range, "invalid" and the "reason".
    """
    if not 0 <= days_ahead <= 365:
        return {"status": "invalid", "reason": "days_ahead must be between 0 and 365."}
    today = datetime.now(NEW_YORK).date()
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = due_cases(connection, today, days_ahead)
    cases = []
    for row in rows:
        cases.append({**_summary(row), "next_deadline": row['next_deadline'], "overdue": row['next_deadline'] < today.isoformat()})
    return {"status": "success", "today": today.isoformat(), "count": len(cases), "cases": cases}

@mcp.tool()
def get_case_details(case_id: int) -> dict:
    """Show everything about one case, with its history and notes.

    Use this when the manager asks about a particular case, or before
    changing one.

    Args:
        case_id: The number of the case, from list_cases.

    Returns:
        A dict with a "status" of "success", the "case", its "history",
        oldest first, and the "notes" people added. If there is no such
        case, "not_found" and the "reason".
    """
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        case = get_case(connection, case_id)
        if case is None:
            return {"status": "not_found", "reason": f"There is no case {case_id}."} 
        history = get_history(connection, case_id)
        notes = get_notes(connection, case_id)
    return {"status": "success", "case": {**_summary(case), "certify_by": case["certify_by"]}, "history": history, "notes": notes}

