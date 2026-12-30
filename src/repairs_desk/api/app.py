import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager, closing

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from google.adk.runners import InMemoryRunner
from pydantic import BaseModel, Field

from repairs_desk.agents.tenant_agent import tenant_agent
from repairs_desk.api.login_api import require_manager, require_tenant, router
from repairs_desk.api.message_limit import allow_message
from repairs_desk.api.web_page import page_router
from repairs_desk.cases.approvals import approve_case, decline_case
from repairs_desk.cases.statuses import ALLOWED_MOVES
from repairs_desk.chat.tenant_chat import APP_NAME, ERROR_TEXT, stream_message
from repairs_desk.deadlines.daily_check import check_every_hour
from repairs_desk.storage.database import (
    DATABASE_FILE,
    connect,
    create_tables,
    find_cases,
    get_case,
    get_history,
    get_notes,
    get_reminders,
)
from repairs_desk.utils.times import local_time

logger = logging.getLogger(__name__)
runner = InMemoryRunner(agent=tenant_agent, app_name=APP_NAME)
running_chats = set()


@asynccontextmanager
async def lifespan(app):
    """Run the deadline check for as long as the app is running."""
    task = asyncio.create_task(check_every_hour())
    yield
    task.cancel()


app = FastAPI(title="Repairs desk", lifespan=lifespan)
app.include_router(router)
app.include_router(page_router)


class DeclineForm(BaseModel):
    """What the Decline button sends."""

    reason: str = Field(max_length=500, description="Why it is declined. The tenant will see this.")


class ChatForm(BaseModel):
    """What the chat page sends."""

    chat_id: str = Field(
        min_length=1, max_length=64, description="Made up by the page for each visit."
    )
    message: str = Field(max_length=2000)


def finish(result):
    """Turn the result of an approval into an answer for the browser.

    Args:
        result: The dict from approve_case or decline_case.

    Returns:
        The same dict if it worked. Otherwise it raises the right error.
    """
    if result["status"] == "success":
        return result
    elif result["status"] == "not_found":
        raise HTTPException(status_code=404, detail="There is no such case.")
    elif result["status"] == "invalid":
        raise HTTPException(status_code=400, detail=result["reason"])
    raise HTTPException(
        status_code=409,
        detail="This case is no longer waiting. Refresh the page to see what changed.",
    )


@app.get("/cases")
def list_cases(status: str = "", user: dict = Depends(require_manager)) -> dict:
    """List cases, emergencies first. Leave status blank for all of them."""
    if status and status not in ALLOWED_MOVES:
        raise HTTPException(status_code=400, detail="There is no such status.")
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        cases = find_cases(connection, status or None)
    for case in cases:
        case["created_at"] = local_time(case["created_at"])
        case["updated_at"] = local_time(case["updated_at"])
    return {"count": len(cases), "cases": cases}


@app.get("/cases/{case_id}")
def show_case(case_id: int, user: dict = Depends(require_manager)) -> dict:
    """Show one case with its history and notes."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        case = get_case(connection, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="There is no such case.")
        history = get_history(connection, case_id)
        notes = get_notes(connection, case_id)
    case["created_at"] = local_time(case["created_at"])
    case["updated_at"] = local_time(case["updated_at"])
    for entry in history:
        entry["changed_at"] = local_time(entry["changed_at"])
    for note in notes:
        note["created_at"] = local_time(note["created_at"])
    return {"case": case, "history": history, "notes": notes}


@app.post("/cases/{case_id}/approve")
def approve(case_id: int, user: dict = Depends(require_manager)) -> dict:
    """Approve a case that is waiting for the manager."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = approve_case(connection, case_id, user["user_id"])
    return finish(result)


@app.post("/cases/{case_id}/decline")
def decline(case_id: int, form: DeclineForm, user: dict = Depends(require_manager)) -> dict:
    """Decline a waiting case. The tenant can see the reason."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = decline_case(connection, case_id, user["user_id"], form.reason)
    return finish(result)


@app.get("/reminders")
def list_reminders(user: dict = Depends(require_manager)) -> dict:
    """List the deadline reminders that still matter."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        reminders = get_reminders(connection)
    for reminder in reminders:
        reminder["created_at"] = local_time(reminder["created_at"])
    return {"count": len(reminders), "reminders": reminders}


async def open_chat(user_id, apartment, chat_id):
    """Find a tenant's chat, or start it if this is the first message.

    Args:
        user_id: The logged-in tenant's ID, as text.
        apartment: The tenant's apartment, from their login.
        chat_id: The chat's ID, from the page.

    Returns:
        The chat's ADK session.
    """
    result = await runner.session_service.get_session(
        app_name=APP_NAME, user_id=user_id, session_id=chat_id
    )
    if result is not None:
        return result
    result = await runner.session_service.create_session(
        app_name=APP_NAME, user_id=user_id, session_id=chat_id, state={"apartment": apartment}
    )
    return result


async def run_chat(user_id, apartment, chat_id, text, updates):
    """Run the agent on one message and put its updates in a queue.

    This runs on its own, so a report is still saved if the tenant
    closes the page.

    Args:
        user_id: The logged-in tenant's ID, as text.
        apartment: The tenant's apartment, from their login.
        chat_id: The chat's ID, from the page.
        text: What the tenant typed.
        updates: An asyncio.Queue. None is put in last.
    """
    try:
        session = await open_chat(user_id, apartment, chat_id)
        async for update in stream_message(runner, user_id, session.id, text):
            await updates.put(update)
    except Exception:
        logger.exception("The tenant chat failed")
        await updates.put({"type": "done", "reply": ERROR_TEXT})
    finally:
        await updates.put(None)


async def read_updates(updates):
    """Yield each update as one line of JSON, until None arrives."""
    while True:
        update = await updates.get()
        if update is None:
            break
        yield json.dumps(update) + "\n"


@app.post("/chat")
async def chat(form: ChatForm, user: dict = Depends(require_tenant)) -> StreamingResponse:
    """Send a tenant's message to the agent and stream its reply."""
    if not form.message.strip():
        raise HTTPException(status_code=400, detail="Please type a message.")
    user_id = str(user["user_id"])
    if not allow_message(user_id, time.monotonic()):
        raise HTTPException(
            status_code=429,
            detail="You've sent a lot of messages. Please try again later. If anyone is in danger, call 911 now.",
        )
    updates = asyncio.Queue()
    task = asyncio.create_task(
        run_chat(user_id, user["apartment"], form.chat_id, form.message.strip(), updates)
    )
    running_chats.add(task)
    task.add_done_callback(running_chats.discard)
    return StreamingResponse(
        read_updates(updates),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
