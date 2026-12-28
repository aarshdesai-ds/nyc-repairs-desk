import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from repairs_desk.cases.statuses import can_move

PROJECT_DIR = Path(__file__).resolve().parents[3]
DATABASE_FILE = Path(os.environ.get("REPAIRS_DATABASE", PROJECT_DIR / "data" / "repairs.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id        INTEGER PRIMARY KEY,
    source         TEXT NOT NULL CHECK (source IN ('tenant', 'city')),
    source_id      TEXT NOT NULL,
    issue_number   INTEGER NOT NULL DEFAULT 1,
    apartment      TEXT,
    description    TEXT NOT NULL,
    major_category TEXT,
    minor_category TEXT,
    problem_code   TEXT,
    urgency        TEXT,
    status         TEXT NOT NULL DEFAULT 'new',
    correct_by     TEXT,
    certify_by     TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (source, source_id, issue_number)
);

CREATE TABLE IF NOT EXISTS history (
    history_id INTEGER PRIMARY KEY,
    case_id    INTEGER NOT NULL REFERENCES cases (case_id),
    old_status TEXT,
    new_status TEXT NOT NULL,
    reason     TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('tenant', 'manager')),
    apartment     TEXT,
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at    TEXT NOT NULL,
    CHECK (role = 'manager' OR apartment IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS login_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users (user_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    note_id    INTEGER PRIMARY KEY,
    case_id    INTEGER NOT NULL REFERENCES cases (case_id),
    user_id    INTEGER NOT NULL REFERENCES users (user_id),
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    reminder_id INTEGER PRIMARY KEY,
    case_id     INTEGER NOT NULL REFERENCES cases (case_id),
    kind        TEXT NOT NULL,
    deadline    TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (case_id, kind, deadline)
);
"""
OPTIONAL_FIELDS = {
    "issue_number": 1,
    "apartment": None,
    "major_category": None,
    "minor_category": None,
    "problem_code": None,
    "urgency": None,
    "correct_by": None,
    "certify_by": None,
}


def connect(path):
    """Open the repairs database, creating the file if needed.

    Rows can be read by column name, and foreign keys are enforced.

    Args:
        path: Path to the database file, or ":memory:" for a temporary one.

    Returns:
        An open sqlite3 connection.
    """
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def create_tables(connection):
    """Create any tables that don't exist yet.

    Args:
        connection: An open connection from connect.
    """
    connection.executescript(SCHEMA)


def utc_now():
    """Return the current UTC time as text, e.g. "2026-12-24T19:53:22+00:00"."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_case(connection, case):
    """Save a new case and its first history entry together.

    Safe to repeat: a case with the same source, source_id and
    issue_number is never saved twice.

    Args:
        connection: An open connection from connect.
        case: A dict with "source", "source_id" and "description". Any
            key in OPTIONAL_FIELDS may be added. "correct_by" and
            "certify_by" must be dates.

    Returns:
        A dict with a "status" of "success" or "already_exists", and the
        "case_id".
    """
    now_utc = utc_now()
    created_at, updated_at = now_utc, now_utc

    row = {**OPTIONAL_FIELDS, **case}
    row["created_at"] = created_at
    row["updated_at"] = updated_at
    correct_by = case.get("correct_by", None)
    certify_by = case.get("certify_by", None)
    if correct_by is not None:
        row["correct_by"] = correct_by.isoformat()
    if certify_by is not None:
        row["certify_by"] = certify_by.isoformat()

    with connection:
        cursor = connection.execute(
            """
            INSERT INTO cases (
                source, source_id, issue_number, apartment, description,
                major_category, minor_category, problem_code, urgency,
                correct_by, certify_by, created_at, updated_at
            )
            VALUES (
                :source, :source_id, :issue_number, :apartment, :description,
                :major_category, :minor_category, :problem_code, :urgency,
                :correct_by, :certify_by, :created_at, :updated_at
            )
            ON CONFLICT (source, source_id, issue_number) DO NOTHING
            """,
            row,
        )

        if cursor.rowcount == 0:
            existing = connection.execute(
                """
                SELECT case_id FROM cases
                WHERE source = :source
                  AND source_id = :source_id
                  AND issue_number = :issue_number
                """,
                row,
            ).fetchone()
            return {"status": "already_exists", "case_id": existing["case_id"]}

        case_id = cursor.lastrowid
        connection.execute(
            """
            INSERT INTO history (case_id, old_status, new_status, reason, changed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (case_id, None, "new", "case created", now_utc),
        )
        return {"status": "success", "case_id": case_id}


def get_case(connection, case_id):
    """Read one case.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.

    Returns:
        The case as a dict with every column, or None if there is no
        case with that ID.
    """
    row = connection.execute(
        "SELECT * FROM cases WHERE case_id = ?",
        (case_id,),
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def change_status(connection, case_id, new_status, reason):
    """Move a case to a new status and record why.

    This is the only way a case should change status. Only an immediate
    emergency can go from "new" straight to "approved".

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.
        new_status: The status to move to.
        reason: A short sentence saying why, kept in the history.

    Returns:
        A dict with a "status":
        "success", with "old_status" and "new_status";
        "not_found" if there is no such case;
        "not_allowed", with "current_status", if the move isn't allowed;
        "approval_required" if the manager must approve it first; or
        "conflict" if something else changed the case first.
    """
    relevant_case = get_case(connection, case_id)
    if relevant_case is None:
        return {"status": "not_found"}
    old_status = relevant_case["status"]
    if not can_move(old_status, new_status):
        return {"status": "not_allowed", "current_status": old_status}
    if (
        old_status == "new"
        and new_status == "approved"
        and relevant_case["urgency"] != "IMMEDIATE EMERGENCY"
    ):
        return {"status": "approval_required"}

    now_utc = utc_now()
    with connection:
        cursor = connection.execute(
            """
            UPDATE cases
            SET status = ?, updated_at = ?
            WHERE case_id = ? AND status = ?
            """,
            (new_status, now_utc, case_id, old_status),
        )

        if cursor.rowcount == 0:
            return {"status": "conflict"}

        connection.execute(
            """
            INSERT INTO history (case_id, old_status, new_status, reason, changed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (case_id, old_status, new_status, reason, now_utc),
        )
        return {"status": "success", "old_status": old_status, "new_status": new_status}


def get_history(connection, case_id):
    """Read everything that has happened to a case.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.

    Returns:
        A list of dicts, one for each change, oldest first. Empty if
        there is no such case.
    """
    results = []
    rows = connection.execute(
        "SELECT * from history WHERE case_id = ? ORDER BY history_id",
        (case_id,),
    ).fetchall()

    for row in rows:
        results.append(dict(row))

    return results


def due_cases(connection, today, days_ahead):
    """List the open cases whose next deadline is close or missed.

    The next deadline is "correct_by" until a case is fixed, and
    "certify_by" after that. Closed cases and cases with no deadline are
    left out.

    Args:
        connection: An open connection from connect.
        today: Today's date, as a date.
        days_ahead: How many days ahead to look, e.g. 3.

    Returns:
        A list of case dicts, the most urgent first, each with an extra
        "next_deadline".
    """
    cases = []
    cutoff = (today + timedelta(days=days_ahead)).isoformat()
    rows = connection.execute(
        """
        SELECT *,
               CASE WHEN status = 'fixed' THEN certify_by
                    ELSE correct_by
               END AS next_deadline
        FROM cases
        WHERE status != 'closed'
          AND next_deadline <= ?
        ORDER BY next_deadline, case_id
        """,
        (cutoff,),
    ).fetchall()

    for row in rows:
        cases.append(dict(row))

    return cases


def cases_for_message(connection, source, source_id):
    """List the cases that came from one message or city notice.

    Args:
        connection: An open connection from connect.
        source: "tenant" or "city".
        source_id: The ID of the message or notice.

    Returns:
        A list of case dicts, in issue order. Empty if there are none.
    """
    cases = []
    rows = connection.execute(
        """
        SELECT * FROM cases
        WHERE source = ? AND source_id = ?
        ORDER BY issue_number
        """,
        (source, source_id),
    ).fetchall()

    for row in rows:
        cases.append(dict(row))
    return cases


def cases_for_tenant(connection, user_id):
    """List a tenant's own cases, newest first.

    Cases from before the account was created are left out, because they
    belong to whoever lived there earlier.

    Args:
        connection: An open connection from connect.
        user_id: The logged-in tenant's ID.

    Returns:
        A list of case dicts. Empty for a manager or an unknown user.
    """
    cases = []
    rows = connection.execute(
        """
        SELECT cases.*
        FROM cases
        JOIN users ON users.apartment = cases.apartment
        WHERE users.user_id = ?
          AND cases.source = 'tenant'
          AND cases.created_at >= users.created_at
        ORDER BY cases.case_id DESC
        """,
        (user_id,),
    ).fetchall()

    for row in rows:
        cases.append(dict(row))
    return cases


def add_note(connection, case_id, user_id, text):
    """Add a note to a case, without changing the case itself.

    This does not check who the case belongs to. The caller must.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.
        user_id: The ID of the user who wrote the note.
        text: The note, already stripped and not blank.

    Returns:
        A dict with a "status": "success", with the "note_id";
        "not_found" if there is no such case; or "closed" if the case is
        closed.
    """
    case = get_case(connection, case_id)
    if case is None:
        return {"status": "not_found"}
    if case["status"] == "closed":
        return {"status": "closed"}
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO notes (case_id, user_id, text, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (case_id, user_id, text, utc_now()),
        )
        return {"status": "success", "note_id": cursor.lastrowid}


def get_notes(connection, case_id):
    """Read the notes on a case, oldest first.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.

    Returns:
        A list of dicts with "note_id", "text", "created_at" and
        "written_by", which is "tenant" or "manager". Empty if there are
        none.
    """
    notes = []
    rows = connection.execute(
        """
        SELECT notes.note_id, notes.text, notes.created_at,
               users.role AS written_by
        FROM notes
        JOIN users ON users.user_id = notes.user_id
        WHERE notes.case_id = ?
        ORDER BY notes.note_id
        """,
        (case_id,),
    ).fetchall()

    for row in rows:
        notes.append(dict(row))
    return notes


def add_reminder(connection, case_id, kind, deadline):
    """Save a deadline reminder, unless the same one already exists.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.
        kind: "overdue", "due_today" or "due_soon".
        deadline: The deadline it is about, as YYYY-MM-DD.

    Returns:
        A dict with a "status": "success", with the "reminder_id", or
        "already_exists".
    """
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO reminders (case_id, kind, deadline, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (case_id, kind, deadline) DO NOTHING
            """,
            (case_id, kind, deadline, utc_now()),
        )
        if cursor.rowcount == 0:
            return {"status": "already_exists"}
        return {"status": "success", "reminder_id": cursor.lastrowid}


def get_reminders(connection):
    """List the deadline reminders that still matter.

    Closed cases, deadlines that have been met and older reminders about
    the same deadline are left out.

    Args:
        connection: An open connection from connect.

    Returns:
        A list of dicts, the earliest deadline first, with "case_id",
        "apartment", "description", "status", "kind", "deadline" and
        "created_at". Empty if there are none.
    """
    reminders = []
    rows = connection.execute(
        """
        SELECT reminders.case_id, cases.apartment, cases.description,
               cases.status, reminders.kind, reminders.deadline,
               reminders.created_at
        FROM reminders
        JOIN cases ON cases.case_id = reminders.case_id
        WHERE cases.status != 'closed'
          AND reminders.deadline = CASE WHEN cases.status = 'fixed' THEN cases.certify_by
                                        ELSE cases.correct_by
                                   END
          AND reminders.reminder_id = (
              SELECT MAX(newer.reminder_id)
              FROM reminders AS newer
              WHERE newer.case_id = reminders.case_id
                AND newer.deadline = reminders.deadline
          )
        ORDER BY reminders.deadline, reminders.case_id
        """
    ).fetchall()

    for row in rows:
        reminders.append(dict(row))
    return reminders


def find_cases(connection, status=None):
    """List cases, emergencies first, then the oldest.

    Args:
        connection: An open connection from connect.
        status: Only list cases with this status. None lists them all,
            including closed ones.

    Returns:
        A list of case dicts. Empty if there are none.
    """
    cases = []
    rows = connection.execute(
        """
        SELECT * FROM cases
        WHERE ? IS NULL OR status = ?
        ORDER BY CASE urgency
                     WHEN 'IMMEDIATE EMERGENCY' THEN 0
                     WHEN 'EMERGENCY' THEN 1
                     ELSE 2
                 END,
                 case_id
        """,
        (status, status),
    ).fetchall()
    for row in rows:
        cases.append(dict(row))
    return cases
