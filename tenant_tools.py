from contextlib import closing

from google.adk.tools import ToolContext
from google.adk.runners import InMemoryRunner

from replies import build_reply
from repairs_service import APP_NAME, handle_message
from repairs_workflow import repairs_workflow
from database import DATABASE_FILE, cases_for_tenant, connect, create_tables

def get_my_cases(tool_context: ToolContext) -> dict:
    """List the tenant's own repair cases, newest first.

    Use this whenever the tenant asks about a repair they reported.

    Returns:
        A dict with a "status" of "success" and "cases", a list with each
        case's "case_id", "problem", "message", "status" and
        "reported_at". "problem" is empty if the type isn't known yet.
        The list is empty if they have no cases.
    """
    user_id = int(tool_context.user_id)
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        rows = cases_for_tenant(connection, user_id)
    cases = []
    for row in rows:
        cases.append({"case_id": row['case_id'],
                      "problem": row['problem_code'],
                      "message": row['description'],
                      "status": row['status'],
                      "reported_at": row['created_at']
        })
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
    message = {"source_id": f"chat-{tool_context.function_call_id}", "apartment": tool_context.state['apartment'], "text": cleaned_description}
    runner = InMemoryRunner(agent = repairs_workflow, app_name = APP_NAME)
    cases = await handle_message(runner, message)
    return {"status": "success", "reply": build_reply(cases)}
