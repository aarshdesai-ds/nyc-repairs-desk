import asyncio
import getpass
import logging
from contextlib import closing

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.agents.tenant_agent import tenant_agent
from repairs_desk.auth.auth import log_in
from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables

APP_NAME = "tenant_chat"
ERROR_TEXT = "Sorry, something went wrong. If anyone is in danger, call 911 now."
logger = logging.getLogger(__name__)

PROGRESS = {
    "get_my_cases": "Checking your cases…",
    "report_problem": "Reporting the problem…",
    "add_details": "Adding this to your case…",
}


async def send_message(runner, user_id, session_id, text):
    """Send one message to the tenant agent and return its reply.

    Args:
        runner: An InMemoryRunner for tenant_agent.
        user_id: The logged-in tenant's ID, as text.
        session_id: The chat session's ID.
        text: What the tenant typed.

    Returns:
        The agent's reply, or ERROR_TEXT if it gave none.
    """
    content = types.Content(role="user", parts=[types.Part(text=text)])
    reply = ERROR_TEXT
    async for event in runner.run_async(
        user_id=user_id, session_id=session_id, new_message=content
    ):
        if event.is_final_response() and event.content and event.content.parts:
            result = "".join(part.text for part in event.content.parts if part.text)
            if result.strip():
                reply = result
    return reply


async def stream_message(runner, user_id, session_id, text):
    """Send one message to the tenant agent and report its progress.

    Args:
        runner: An InMemoryRunner for tenant_agent.
        user_id: The logged-in tenant's ID, as text.
        session_id: The chat session's ID.
        text: What the tenant typed.

    Yields:
        Dicts with a "type": "status" and "text" when a tool starts,
        "text" and "text" for each new piece of the reply, and at the
        end one "done" with the whole "reply", or ERROR_TEXT if the
        agent gave none.
    """
    content = types.Content(role="user", parts=[types.Part(text=text)])
    reply = ERROR_TEXT
    async for event in runner.run_async(
        user_id=user_id,
        session_id=session_id,
        new_message=content,
        run_config=RunConfig(streaming_mode=StreamingMode.SSE),
    ):
        piece = ""
        if event.content and event.content.parts:
            piece = "".join(
                part.text for part in event.content.parts if part.text and not part.thought
            )
        if event.partial:
            if piece:
                yield {"type": "text", "text": piece}
            continue
        for call in event.get_function_calls():
            if call.name in PROGRESS:
                yield {"type": "status", "text": PROGRESS[call.name]}
        if event.is_final_response() and piece.strip():
            reply = piece
    yield {"type": "done", "reply": reply}


async def main():
    """Log a tenant in and let them chat with the agent."""
    email = input("Email: ")
    password = getpass.getpass("Password (hidden): ")
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        login = log_in(connection, email, password)
    if login["status"] != "success":
        print("The email or password is wrong.")
        return
    user = login["user"]
    if user["role"] != "tenant":
        print("This chat is for tenants. Please use a tenant account.")
        return
    runner = InMemoryRunner(agent=tenant_agent, app_name=APP_NAME)
    user_id = str(user["user_id"])
    session = await runner.session_service.create_session(
        app_name=APP_NAME, user_id=user_id, state={"apartment": user["apartment"]}
    )
    print("Hi! Tell me about a repair, or type quit to leave.")
    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input.lower() == "quit":
            break
        try:
            reply = await send_message(runner, user_id, session.id, user_input)
        except Exception:
            logger.exception("The tenant chat failed")
            reply = ERROR_TEXT
        print(f"Agent: {reply}")


if __name__ == "__main__":
    asyncio.run(main())
