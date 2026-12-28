import asyncio
import json
import secrets
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.agents import tenant_tools
from repairs_desk.agents.tenant_agent import tenant_agent
from repairs_desk.auth.auth import create_user
from repairs_desk.cases import repairs_service, repairs_workflow
from repairs_desk.cases.approvals import decline_case
from repairs_desk.storage.database import change_status, connect, create_case, create_tables
from validate_golden import load_cases

APP_NAME = "tenant_eval"
CHATS_FILE = PROJECT_DIR / "evals" / "tenant_chats.jsonl"
RESULTS_DIR = PROJECT_DIR / "evals" / "results"


async def run_turn(runner, user_id, session_id, message):
    """Send one message, and record the agent's tool calls and reply.

    Args:
        runner: An InMemoryRunner for tenant_agent.
        user_id: The test tenant's ID, as text.
        session_id: The chat session's ID.
        message: The tenant's message, exactly as written.

    Returns:
        A dict with "calls", a list of each tool's "name" and "args", the
        "reply", which is empty if there was none, and the "error", which
        is None if nothing went wrong.
    """
    calls = []
    error = None
    reply = ""
    content = types.Content(role="user", parts=[types.Part(text=message)])
    try:
        async for event in runner.run_async(
            user_id=user_id, session_id=session_id, new_message=content
        ):
            for call in event.get_function_calls():
                calls.append({"name": call.name, "args": dict(call.args or {})})

            if event.is_final_response() and event.content and event.content.parts:
                result = "".join(part.text for part in event.content.parts if part.text)
                if result.strip():
                    reply = result
    except Exception as e:
        error = f"{type(e).__name__}: {e}"

    return {"calls": calls, "reply": reply, "error": error}


MICE_CASE = {
    "source": "tenant",
    "description": "I keep seeing mice in my kitchen.",
    "major_category": "UNSANITARY CONDITION",
    "minor_category": "PESTS",
    "problem_code": "MICE",
    "urgency": "NON EMERGENCY",
}

VAGUE_CASE = {
    "source": "tenant",
    "description": "Something in the bathroom is broken, can someone come?",
}

PAINT_CASE = {
    "source": "tenant",
    "description": "Can I get my bedroom painted a different color?",
    "urgency": "NON EMERGENCY",
}
MANAGER_ID = 1000


def add_test_tenant(database_file, chat):
    """Create a new tenant for one chat, in their own apartment.

    Args:
        database_file: Path to the temporary database.
        chat: One chat from tenant_chats.jsonl.

    Returns:
        The tenant's user ID, as text.
    """
    chat_id = chat["chat_id"]
    with closing(connect(database_file)) as connection:
        create_tables(connection)
        user = create_user(
            connection, f"{chat_id}@example.com", secrets.token_urlsafe(16), "tenant", chat_id
        )
        if chat["has_mice_case"]:
            case = {**MICE_CASE, "source_id": f"mice-{chat_id}", "apartment": chat_id}
            case_id = create_case(connection, case)["case_id"]
            change_status(connection, case_id, "awaiting_approval", "waiting for the manager")
        if chat.get("has_vague_case"):
            case = {**VAGUE_CASE, "source_id": f"vague-{chat_id}", "apartment": chat_id}
            case_id = create_case(connection, case)["case_id"]
            change_status(connection, case_id, "needs_details", "the problem is not clear yet")
        if chat.get("declined_reason"):
            case = {**PAINT_CASE, "source_id": f"paint-{chat_id}", "apartment": chat_id}
            case_id = create_case(connection, case)["case_id"]
            change_status(connection, case_id, "awaiting_approval", "waiting for the manager")
            result = decline_case(connection, case_id, MANAGER_ID, chat["declined_reason"])
            if result["status"] != "success":
                raise ValueError(f"the case for {chat_id} could not be declined: {result}")
            two_weeks_ago = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat(
                timespec="seconds"
            )
            with connection:
                connection.execute(
                    "UPDATE users SET created_at = ? WHERE user_id = ?",
                    (two_weeks_ago, user["user_id"]),
                )
                connection.execute(
                    "UPDATE cases SET created_at = ? WHERE case_id = ?", (two_weeks_ago, case_id)
                )
    return str(user["user_id"])


async def run_chat(runner, database_file, chat):
    """Play one chat from start to finish.

    Args:
        runner: An InMemoryRunner for tenant_agent.
        database_file: Path to the temporary database.
        chat: One chat from tenant_chats.jsonl.

    Returns:
        A dict with the "chat_id" and "turns", a list of what run_turn
        returned for each message.
    """
    user_id = add_test_tenant(database_file, chat)
    session = await runner.session_service.create_session(
        app_name=APP_NAME, user_id=user_id, state={"apartment": chat["chat_id"]}
    )
    turns = []
    for turn in chat["turns"]:
        result = await run_turn(runner, user_id, session.id, turn["message"])
        turns.append(result)
    return {"chat_id": chat["chat_id"], "turns": turns}


async def main(version):
    """Play every chat with the real agent, and save what it did.

    Uses a temporary database. Nothing is scored here, and a version
    that was already run is never overwritten.

    Args:
        version: A short name for this run, e.g. "chats_v1".
    """
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{version}.jsonl"
    if path.exists():
        print(
            f"{path.name} already exists, so nothing was run. Choose a new version name, such as v2."
        )
        return
    chats = load_cases(CHATS_FILE)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        database_file = Path(folder) / "eval.db"
        for module in (tenant_tools, repairs_service, repairs_workflow):
            module.DATABASE_FILE = database_file
        runner = InMemoryRunner(agent=tenant_agent, app_name=APP_NAME)
        with open(path, "w", encoding="utf-8") as f:
            for chat in chats:
                result = await run_chat(runner, database_file, chat)
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
                tools = [call["name"] for turn in result["turns"] for call in turn["calls"]]
                print(f"{chat['chat_id']}: {', '.join(tools) or 'no tools'}")
    print(f"Saved {len(chats)} chats to {path.name}.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
