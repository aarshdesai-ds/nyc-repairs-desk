import asyncio
import getpass
import logging
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv
from google.adk.runners import InMemoryRunner

from repairs_desk.auth.auth import log_in
from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables, get_reminders
from repairs_desk.agents.manager_agent import manager_agent
from repairs_desk.chat.tenant_chat import send_message
from repairs_desk.deadlines.deadline_checks import reminder_text

load_dotenv(Path(__file__).resolve().parents[3] / ".env")
logger = logging.getLogger(__name__)

APP_NAME = "manager_chat"
ERROR_TEXT = "Sorry, something went wrong. Check the case before you try again."

async def main():
    """Log a manager in and let them chat with the assistant."""
    email = input("Email: ")
    password = getpass.getpass("Password (hidden): ")
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        login = log_in(connection, email, password)
    if login["status"] != "success":
        print("The email or password is wrong.")
        return
    user = login["user"]
    if user["role"] != "manager":
        print("This assistant is for the manager. Please use a manager account.")
        return
    runner = InMemoryRunner(agent = manager_agent, app_name = APP_NAME)
    user_id = str(user['user_id'])
    session = await runner.session_service.create_session(user_id = user_id, app_name = APP_NAME)
    print("Hi! Ask me about your repair cases, or type quit to leave.")
    with closing(connect(DATABASE_FILE)) as connection:
        reminders = get_reminders(connection)
        if reminders:
            print("Deadlines that need your attention:")
            for reminder in reminders:
                print(reminder_text(reminder))
    try:
        while True:
            user_input = input("You: ").strip()
            if not user_input:
                continue
            if user_input.lower() == "quit":
                break
            try:
                reply = await send_message(runner, user_id, session.id, user_input)
            except Exception as e:
                logger.exception("The manager chat failed")
                reply = ERROR_TEXT
            print(f"Assistant: {reply}")
    finally:
        await runner.close()

if __name__ == "__main__":
    asyncio.run(main())