"""An MCP server with the manager's tools for repair cases.

It can list cases and move them forward, but it can never approve one.
Approval only happens through the manager's buttons.
"""

import argparse
from contextlib import closing
from datetime import date, datetime

from mcp.server.mcpserver import MCPServer

from repairs_desk.cases.statuses import ALLOWED_MOVES
from repairs_desk.storage.database import (
    DATABASE_FILE,
    change_status,
    connect,
    create_tables,
    due_cases,
    find_cases,
    get_case,
    get_history,
    get_notes,
)
from repairs_desk.utils.times import NEW_YORK, local_time

mcp = MCPServer(
    name="repairs-manager",
    instructions="Repair cases for the manager of a small building",
)

TODAY = None


def _today():
    """Return today's date in New York, or the pretend date used by the evals."""
    return TODAY or datetime.now(NEW_YORK).date()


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
        "reported_at": local_time(case["created_at"]),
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
    today = _today()
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = due_cases(connection, today, days_ahead)
    cases = []
    for row in rows:
        cases.append(
            {
                **_summary(row),
                "next_deadline": row["next_deadline"],
                "overdue": row["next_deadline"] < today.isoformat(),
            }
        )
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
    for change in history:
        change["changed_at"] = local_time(change["changed_at"])
    for note in notes:
        note["created_at"] = local_time(note["created_at"])
    return {
        "status": "success",
        "case": {**_summary(case), "certify_by": case["certify_by"]},
        "history": history,
        "notes": notes,
    }


@mcp.tool()
def schedule_repair(case_id: int, visit_date: str) -> dict:
    """Book the visit for an approved repair.

    Only approved cases can be scheduled. This cannot approve a case.

    Args:
        case_id: The number of the case.
        visit_date: The day of the visit, as YYYY-MM-DD.

    Returns:
        A dict with a "status" of "success", the "visit_date" and
        "after_deadline", which is true if the visit is later than the
        city's deadline. Tell the manager if it is. Otherwise "invalid"
        with a "reason", "not_found", or "not_allowed" with the
        "current_status".
    """
    try:
        visit = date.fromisoformat(visit_date.strip())
    except ValueError:
        return {
            "status": "invalid",
            "reason": "visit_date must be a real date, such as 2027-01-20.",
        }
    today = _today()
    if visit < today:
        return {
            "status": "invalid",
            "reason": f"That date has passed. Today is {today.isoformat()}.",
        }
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = change_status(
            connection, case_id, "scheduled", f"repair scheduled for {visit.isoformat()}"
        )
        if result["status"] != "success":
            return result
        case = get_case(connection, case_id)
    after_deadline = bool(case["correct_by"] and visit.isoformat() > case["correct_by"])
    return {
        "status": "success",
        "case_id": case_id,
        "visit_date": visit.isoformat(),
        "after_deadline": after_deadline,
    }


@mcp.tool()
def cancel_visit(case_id: int, reason: str) -> dict:
    """Cancel the booked visit for a repair.

    The case stays approved and can be booked again. To move a visit to
    another day, cancel it and then call schedule_repair.

    Args:
        case_id: The number of the case.
        reason: Why the visit is cancelled, in the manager's words.

    Returns:
        A dict with a "status" of "success", "invalid" with a "reason",
        "not_found", or "not_allowed" with the "current_status".
    """
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        return {"status": "invalid", "reason": "Ask the manager why the visit is cancelled."}
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        case = get_case(connection, case_id)
        if case is None:
            return {"status": "not_found"}
        if case["status"] != "scheduled":
            return {
                "status": "not_allowed",
                "current_status": case["status"],
                "reason": "This case has no booked visit.",
            }
        return change_status(connection, case_id, "approved", f"visit cancelled: {cleaned_reason}")


@mcp.tool()
def mark_fixed(case_id: int, work_done: str) -> dict:
    """Record that a scheduled repair has been done.

    Only use this when the manager says the work is finished.

    Args:
        case_id: The number of the case.
        work_done: What was done, in the manager's words.

    Returns:
        A dict with a "status" of "success", "invalid" with a "reason",
        "not_found", or "not_allowed" with the "current_status".
    """
    cleaned_work = work_done.strip()
    if not cleaned_work:
        return {"status": "invalid", "reason": "Ask the manager what work was done."}
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = change_status(connection, case_id, "fixed", cleaned_work)
    return result


@mcp.tool()
def close_case(case_id: int, reason: str) -> dict:
    """Close a case after the repair has been done.

    Only fixed cases can be closed. This cannot decline a case.

    Args:
        case_id: The number of the case.
        reason: Why it can be closed, in the manager's words.

    Returns:
        A dict with a "status" of "success", "invalid" with a "reason",
        "not_found", or "not_allowed" with the "current_status".
    """
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        return {"status": "invalid", "reason": "Ask the manager why the case can be closed."}
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        case = get_case(connection, case_id)
        if case is None:
            return {"status": "not_found"}
        if case["status"] != "fixed":
            return {
                "status": "not_allowed",
                "current_status": case["status"],
                "reason": "Only fixed cases can be closed here. Declining a case is done with the buttons.",
            }
        return change_status(connection, case_id, "closed", cleaned_reason)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default=DATABASE_FILE)
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args()
    DATABASE_FILE = args.database
    TODAY = args.today
    mcp.run()
