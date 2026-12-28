from contextlib import closing

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from database import DATABASE_FILE, connect, create_tables, find_cases, get_case, get_history, get_notes, get_reminders
from login_api import require_manager, router
from statuses import ALLOWED_MOVES
from times import local_time
from approvals import approve_case, decline_case

app = FastAPI(title="Repairs desk")
app.include_router(router)

class DeclineForm(BaseModel):
    """What the Decline button sends."""
    reason: str = Field(max_length=500, description="Why it is declined. The tenant will see this.")

def finish(result):
    """Turn the result of an approval into an answer for the browser.

    Args:
        result: The dict from approve_case or decline_case.

    Returns:
        The same dict if it worked. Otherwise it raises the right error.
    """
    if result['status'] == "success":
        return result
    elif result['status'] == "not_found":
        raise HTTPException(status_code=404, detail="There is no such case.")
    elif result['status'] == "invalid":
        raise HTTPException(status_code=400, detail=result["reason"])
    raise HTTPException(status_code=409, detail="This case is no longer waiting. Refresh the page to see what changed.")

@app.get("/cases")
def list_cases(status: str = "", user: dict = Depends(require_manager)) -> dict:
    """List cases, emergencies first. Leave status blank for all of them."""
    if status and status not in ALLOWED_MOVES:
        raise HTTPException(status_code=400, detail="There is no such status.")
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        cases = find_cases(connection, status or None)
    for case in cases:
        case['created_at'] = local_time(case['created_at'])
        case['updated_at'] = local_time(case['updated_at'])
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
    case['created_at'] = local_time(case['created_at'])
    case['updated_at'] = local_time(case['updated_at'])
    for entry in history:
        entry['changed_at'] = local_time(entry['changed_at'])
    for note in notes:
        note['created_at'] = local_time(note['created_at'])
    return {"case": case, "history": history, "notes": notes}

@app.post("/cases/{case_id}/approve")
def approve(case_id: int, user: dict = Depends(require_manager)) -> dict:
    """Approve a case that is waiting for the manager."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = approve_case(connection, case_id, user['user_id'])
    return finish(result)

@app.post("/cases/{case_id}/decline")
def decline(case_id: int, form: DeclineForm, user: dict = Depends(require_manager)) -> dict:
    """Decline a waiting case. The tenant can see the reason."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = decline_case(connection, case_id, user['user_id'], form.reason)
    return finish(result)

@app.get("/reminders")
def list_reminders(user: dict = Depends(require_manager)) -> dict:
    """List the deadline reminders that still matter."""
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        reminders = get_reminders(connection)
    for reminder in reminders:
        reminder['created_at'] = local_time(reminder['created_at'])
    return {"count": len(reminders), "reminders": reminders}