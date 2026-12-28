import asyncio
import logging
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[3] / ".env")

from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.cases.intake_cases import save_cases, start_case
from repairs_desk.cases.repairs_workflow import repairs_workflow
from repairs_desk.cases.replies import build_reply
from repairs_desk.storage.database import DATABASE_FILE, cases_for_message, connect, create_tables

APP_NAME = "repairs_desk"
logger = logging.getLogger(__name__)


async def handle_message(runner, message):
    """Run one tenant message through the workflow.

    If the workflow fails, a case is still created so a person can read
    the message.

    Args:
        runner: An InMemoryRunner for repairs_workflow.
        message: A dict with "source_id", "apartment" and "text".

    Returns:
        A list of the cases for this message, as dicts. Empty if it
        wasn't about a repair.
    """
    session = await runner.session_service.create_session(
        app_name=APP_NAME, user_id=message["apartment"], state={"message": message}
    )
    content = types.Content(role="user", parts=[types.Part(text=message["text"])])
    try:
        async for event in runner.run_async(
            user_id=message["apartment"], session_id=session.id, new_message=content
        ):
            pass
    except Exception:
        logger.exception("The workflow failed for message %s", message["source_id"])
        case = start_case(message=message, issue_number=1)
        plans = [
            {
                "case": case,
                "next_status": "needs_review",
                "reason": "the agent could not read this message",
            }
        ]
        with closing(connect(DATABASE_FILE)) as connection:
            create_tables(connection=connection)
            save_cases(connection=connection, plans=plans)

    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection=connection)
        return cases_for_message(
            connection=connection, source="tenant", source_id=message["source_id"]
        )


if __name__ == "__main__":
    runner = InMemoryRunner(agent=repairs_workflow, app_name=APP_NAME)
    cases = asyncio.run(
        handle_message(
            runner,
            {
                "source_id": "test-1",
                "apartment": "3B",
                "text": "There are mice in my kitchen and the bathroom tap water is scalding hot",
            },
        )
    )
    for case in cases:
        print(f"{case['case_id']} {case['problem_code']} {case['status']}")
    print(build_reply(cases))
