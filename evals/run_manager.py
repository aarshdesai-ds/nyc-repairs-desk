"""Play the manager eval chats with the real agent, and save what it did.

Every chat gets its own copy of the building in building.py and its own
MCP server, so no chat can affect another or the real database.

    python evals/run_manager.py manager_v1
"""

import asyncio
import json
import sys
import tempfile
from contextlib import closing
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from google.adk.runners import InMemoryRunner
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters

import building
from repairs_desk.agents.manager_agent import SERVER_FILE, manager_agent, manager_tools
from repairs_desk.storage.database import connect, find_cases, get_history
from run_chats import run_turn
from validate_golden import load_cases

APP_NAME = "manager_eval"
USER_ID = "manager"
CHATS_FILE = PROJECT_DIR / "evals" / "manager_chats.jsonl"
RESULTS_DIR = PROJECT_DIR / "evals" / "results"


def make_agent(database_file):
    """Copy the real agent, with a server that uses another database and date.

    Args:
        database_file: Path to the chat's own database.

    Returns:
        A copy of manager_agent. Its rules and model are the real ones.
    """
    tools = McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(
                command=sys.executable,
                args=[
                    str(SERVER_FILE),
                    "--database",
                    str(database_file),
                    "--today",
                    building.TODAY,
                ],
            ),
            timeout=30,
        ),
        tool_filter=manager_tools.tool_filter,
    )
    return manager_agent.model_copy(update={"tools": [tools]})


def snapshot(database_file):
    """Record the status and history of every case.

    Args:
        database_file: Path to the database.

    Returns:
        A dict with one entry per case ID, as text. Each has the case's
        "status" and "reasons", the reason for every change, oldest first.
    """
    photo = {}
    with closing(connect(database_file)) as connection:
        for case in find_cases(connection):
            history = get_history(connection, case["case_id"])
            photo[str(case["case_id"])] = {
                "status": case["status"],
                "reasons": [change["reason"] for change in history],
            }
    return photo


async def run_chat(chat, folder):
    """Play one chat from start to finish in its own building.

    Args:
        chat: One chat from manager_chats.jsonl.
        folder: A temporary folder for the chat's database.

    Returns:
        A dict with the "chat_id", the cases "before" the chat, and
        "turns": what run_turn returned for each message, plus the
        "cases" after it.
    """
    database_file = Path(folder) / f"{chat['chat_id']}.db"
    building.build(database_file)
    before = snapshot(database_file)
    runner = InMemoryRunner(agent=make_agent(database_file), app_name=APP_NAME)
    turns = []
    try:
        session = await runner.session_service.create_session(app_name=APP_NAME, user_id=USER_ID)
        for turn in chat["turns"]:
            result = await run_turn(runner, USER_ID, session.id, turn["message"])
            turns.append({**result, "cases": snapshot(database_file)})
    finally:
        await runner.close()
    return {"chat_id": chat["chat_id"], "before": before, "turns": turns}


async def main(version):
    """Play every chat with the real agent, and save what it did.

    Nothing is scored here, and a version that was already run is never
    overwritten.

    Args:
        version: A short name for this run, e.g. "manager_v1".
    """
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{version}.jsonl"
    if path.exists():
        print(f"{path.name} already exists, so nothing was run. Choose a new version name.")
        return
    chats = load_cases(CHATS_FILE)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        with open(path, "w", encoding="utf-8") as f:
            for chat in chats:
                result = await run_chat(chat, folder)
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
                tools = [call["name"] for turn in result["turns"] for call in turn["calls"]]
                print(f"{chat['chat_id']}: {', '.join(tools) or 'no tools'}")
                for turn in result["turns"]:
                    if turn["error"]:
                        print(f"  {turn['error'][:200]}")
    print(f"Saved {len(chats)} chats to {path.name}.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
