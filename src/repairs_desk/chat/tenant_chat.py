import asyncio
import getpass
import logging
from contextlib import closing

from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.agents.tenant_agent import tenant_agent
from repairs_desk.auth.auth import log_in
from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables

APP_NAME = "tenant_chat"
ERROR_TEXT = "Sorry, something went wrong. If anyone is in danger, call 911 now."
logger = logging.getLogger(__name__)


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
