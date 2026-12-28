from contextlib import closing

from google.adk.runners import InMemoryRunner
from google.adk.tools import ToolContext

from repairs_desk.cases.approvals import decline_reason
from repairs_desk.cases.repairs_service import APP_NAME, handle_message
from repairs_desk.cases.repairs_workflow import repairs_workflow
from repairs_desk.cases.replies import build_reply
from repairs_desk.storage.database import (
    DATABASE_FILE,
    add_note,
    cases_for_tenant,
    change_status,
    connect,
    create_tables,
    get_history,
)
from repairs_desk.utils.times import local_time


def get_my_cases(tool_context: ToolContext) -> dict:
    """List the tenant's own repair cases, newest first.

    Use this whenever the tenant asks about a repair they reported.

    Returns:
        A dict with a "status" of "success" and "cases", a list with each
        case's "case_id", "problem", "message", "status", "reported_at"
        and "declined_because". "problem" is empty if the type isn't
        known yet. "declined_because" is the manager's explanation if
        they declined the case, and empty if they didn't. The list is
        empty if they have no cases.
    """
    user_id = int(tool_context.user_id)
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = cases_for_tenant(connection, user_id)
        cases = []
        for row in rows:
            history = get_history(connection, row["case_id"])
            cases.append(
                {
                    "case_id": row["case_id"],
                    "problem": row["problem_code"],
                    "message": row["description"],
                    "status": row["status"],
                    "reported_at": local_time(row["created_at"]),
                    "declined_because": decline_reason(history),
                }
            )
    return {"status": "success", "cases": cases}


async def report_problem(description: str, tool_context: ToolContext) -> dict:
    """Report a new repair problem for the tenant.

    Use this when the tenant describes something that needs fixing. Do
    not use it for a problem they have already reported.

    Args:
        description: What is wrong, in the tenant's own words. Include
            every problem and every sign of danger they mentioned, and
            do not make it sound milder or more serious.

    Returns:
        A dict with a "status" of "success" and the "reply" to give the
        tenant word for word, or "invalid" and the "reason".
    """
    cleaned_description = description.strip()
    if not cleaned_description:
        return {"status": "invalid", "reason": "Ask the tenant what the problem is."}
    message = {
        "source_id": f"chat-{tool_context.function_call_id}",
        "apartment": tool_context.state["apartment"],
        "text": cleaned_description,
    }
    runner = InMemoryRunner(agent=repairs_workflow, app_name=APP_NAME)
    cases = await handle_message(runner, message)
    return {"status": "success", "reply": build_reply(cases)}


async def add_details(case_id: int, details: str, tool_context: ToolContext) -> dict:
    """Add information to a case the tenant already has.

    Use this when the tenant tells you something new about a problem they
    already reported, or answers a question about it. Never use it for a
    different problem, or for any sign of danger such as gas, fire or
    smoke. Use report_problem for those.

    Args:
        case_id: The number of the case, from get_my_cases.
        details: What the tenant added, in their own words.

    Returns:
        A dict with a "status" of "success" and the "reply" to give the
        tenant word for word. Any other status comes with a "reason".
    """
    cleaned_details = details.strip()
    if not cleaned_details:
        return {"status": "invalid", "reason": "Ask the tenant what they want to add."}
    user_id = int(tool_context.user_id)
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = cases_for_tenant(connection, user_id)
    case = [c for c in rows if c["case_id"] == case_id]
    if not case:
        return {"status": "not_found", "reason": "The tenant has no case with that number."}
    case = case[0]
    if case["status"] in ["fixed", "closed"]:
        return {
            "status": "finished",
            "reason": "This case is finished. If the problem is back, report it as a new one.",
        }
    elif case["status"] == "needs_details":
        message = {
            "source_id": f"chat-{tool_context.function_call_id}",
            "apartment": tool_context.state["apartment"],
            "text": f"{case['description']}\n{cleaned_details}",
        }
        runner = InMemoryRunner(agent=repairs_workflow, app_name=APP_NAME)
        cases = await handle_message(runner, message)
        if cases:
            with closing(connect(DATABASE_FILE)) as connection:
                change_status(
                    connection,
                    case_id,
                    "closed",
                    f"replaced by case {cases[0]['case_id']} after the tenant added details",
                )
            return {"status": "success", "reply": build_reply(cases)}
    with closing(connect(DATABASE_FILE)) as connection:
        add_note(connection, case_id, user_id, cleaned_details)
        return {"status": "success", "reply": f"I've added that to case {case_id}."}
