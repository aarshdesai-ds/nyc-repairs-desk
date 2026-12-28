from contextlib import closing

from google.adk import Workflow
from google.adk.agents.context import Context

from repairs_desk.agents.intake_agent import CATALOG, intake_agent
from repairs_desk.cases.intake_cases import plan_cases, save_cases
from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables


def record_cases(ctx: Context, node_input: dict):
    """Save the cases found in one tenant message.

    Args:
        ctx: The workflow context. Its state must hold the "message".
        node_input: The Intake agent's answer.

    Returns:
        A dict with the "case_ids" of the saved cases.
    """
    message = ctx.state["message"]
    plans = plan_cases(message, node_input, CATALOG)
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        saved_cases = save_cases(connection, plans)
    case_ids = [case['case_id'] for case in saved_cases]
    return {"case_ids": case_ids}

repairs_workflow = Workflow(
    name = "repairs_workflow",
    edges= [
        ("START", intake_agent, record_cases),
    ],
)
