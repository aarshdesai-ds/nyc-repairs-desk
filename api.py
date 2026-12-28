from contextlib import closing

from fastapi import Depends, FastAPI, HTTPException

from database import DATABASE_FILE, connect, create_tables, find_cases, get_case, get_history, get_notes
from login_api import require_manager, router
from statuses import ALLOWED_MOVES
from times import local_time

app = FastAPI(title="Repairs desk")
app.include_router(router)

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