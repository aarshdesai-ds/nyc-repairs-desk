"""Tests for database.py, which saves cases and their history.

Every test gets its own temporary database, so data/repairs.db is never
touched. The clock is faked, so times are predictable.
"""

import os
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timezone

import pytest

from repairs_desk.storage import database

FIRST_TIME = "2026-12-24T10:00:00+00:00"
LATER_TIME = "2026-12-24T11:00:00+00:00"
TODAY = date(2026, 12, 24)


@pytest.fixture
def connection(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "utc_now", lambda: FIRST_TIME)
    connection = database.connect(tmp_path / "test.db")
    database.create_tables(connection)
    yield connection
    connection.close()


def tenant_case(**changes):
    return {"source": "tenant", "source_id": "m1", "description": "No heat.", **changes}


def add(connection, **changes):
    result = database.create_case(connection, tenant_case(**changes))
    assert result["status"] == "success"
    return result["case_id"]


def move(connection, case_id, *statuses):
    for status in statuses:
        result = database.change_status(connection, case_id, status, "test")
        assert result["status"] == "success", result


def count(connection, table):
    return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# --- connect, create_tables and utc_now ------------------------------------


def test_create_tables_twice_keeps_the_data(connection):
    case_id = add(connection)
    database.create_tables(connection)
    assert database.get_case(connection, case_id)["description"] == "No heat."


def test_history_needs_a_real_case(connection):
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO history (case_id, new_status, reason, changed_at)"
            " VALUES (999, 'new', 'x', 'x')"
        )


def test_utc_now_has_the_time_and_utc_zone():
    text = database.utc_now()
    parsed = datetime.fromisoformat(text)
    assert text.endswith("+00:00") and "." not in text
    assert abs((datetime.now(timezone.utc) - parsed).total_seconds()) < 5


# --- create_case and get_case ----------------------------------------------


def test_create_case_fills_in_the_defaults(connection):
    assert database.create_case(connection, tenant_case()) == {"status": "success", "case_id": 1}
    assert database.get_case(connection, 1) == {
        "case_id": 1,
        "source": "tenant",
        "source_id": "m1",
        "issue_number": 1,
        "apartment": None,
        "description": "No heat.",
        "major_category": None,
        "minor_category": None,
        "problem_code": None,
        "urgency": None,
        "status": "new",
        "correct_by": None,
        "certify_by": None,
        "created_at": FIRST_TIME,
        "updated_at": FIRST_TIME,
    }


def test_create_case_saves_every_field(connection):
    case = {
        "source": "city",
        "source_id": "19329466",
        "issue_number": 2,
        "apartment": "4C",
        "description": "Mice",
        "major_category": "UNSANITARY CONDITION",
        "minor_category": "PESTS",
        "problem_code": "MICE",
        "urgency": "NON EMERGENCY",
        "correct_by": date(2026, 12, 6),
        "certify_by": date(2026, 12, 11),
    }
    case_id = database.create_case(connection, case)["case_id"]
    saved = database.get_case(connection, case_id)
    expected = {**case, "correct_by": "2026-12-06", "certify_by": "2026-12-11"}
    assert {key: saved[key] for key in case} == expected


def test_create_case_does_not_change_the_callers_dict(connection):
    case = tenant_case(correct_by=date(2026, 12, 6))
    before = dict(case)
    database.create_case(connection, case)
    assert case == before


def test_create_case_starts_the_history(connection):
    case_id = add(connection)
    assert database.get_history(connection, case_id) == [
        {
            "history_id": 1,
            "case_id": case_id,
            "old_status": None,
            "new_status": "new",
            "reason": "case created",
            "changed_at": FIRST_TIME,
        }
    ]


def test_the_same_case_is_saved_once(connection):
    add(connection, source_id="other")
    case_id = add(connection)
    again = database.create_case(connection, tenant_case(description="Changed"))
    assert again == {"status": "already_exists", "case_id": case_id}
    assert database.get_case(connection, case_id)["description"] == "No heat."
    assert count(connection, "cases") == count(connection, "history") == 2


def test_a_repeat_gives_back_its_own_id(connection):
    cases = [{}, {"issue_number": 2}, {"source_id": "m2"}, {"source": "city"}]
    ids = [add(connection, **changes) for changes in cases]
    repeats = [database.create_case(connection, tenant_case(**changes)) for changes in cases]
    assert repeats == [{"status": "already_exists", "case_id": i} for i in ids]


@pytest.mark.parametrize("changes", [{"issue_number": 2}, {"source_id": "m2"}, {"source": "city"}])
def test_a_different_issue_message_or_source_is_a_new_case(connection, changes):
    assert add(connection) != add(connection, **changes)


def test_unknown_source_is_an_error_not_a_duplicate(connection):
    with pytest.raises(sqlite3.IntegrityError):
        database.create_case(connection, tenant_case(source="email"))


def test_message_text_cannot_change_the_query(connection):
    nasty = "x'); DROP TABLE cases;--"
    case_id = add(connection, description=nasty)
    assert database.get_case(connection, case_id)["description"] == nasty


def test_case_is_not_saved_if_its_history_fails(connection):
    connection.execute("DROP TABLE history")
    with pytest.raises(sqlite3.OperationalError):
        database.create_case(connection, tenant_case())
    assert count(connection, "cases") == 0


def test_get_case_that_does_not_exist(connection):
    assert database.get_case(connection, 999) is None


# --- change_status ---------------------------------------------------------


def test_change_status_updates_the_case_and_its_history(connection, monkeypatch):
    case_id, other_id = add(connection), add(connection, source_id="m2")
    monkeypatch.setattr(database, "utc_now", lambda: LATER_TIME)
    result = database.change_status(connection, case_id, "awaiting_approval", "Needs a plumber")
    assert result == {"status": "success", "old_status": "new", "new_status": "awaiting_approval"}
    case = database.get_case(connection, case_id)
    assert (case["status"], case["created_at"], case["updated_at"]) == (
        "awaiting_approval",
        FIRST_TIME,
        LATER_TIME,
    )
    last = database.get_history(connection, case_id)[-1]
    assert (last["old_status"], last["new_status"], last["reason"], last["changed_at"]) == (
        "new",
        "awaiting_approval",
        "Needs a plumber",
        LATER_TIME,
    )
    assert database.get_case(connection, other_id)["status"] == "new"


def test_change_status_of_a_missing_case(connection):
    assert database.change_status(connection, 999, "closed", "x") == {"status": "not_found"}


@pytest.mark.parametrize("new_status", ["fixed", "new", "banana"])
def test_move_that_is_not_allowed_changes_nothing(connection, new_status):
    case_id = add(connection)
    assert database.change_status(connection, case_id, new_status, "x") == {
        "status": "not_allowed",
        "current_status": "new",
    }
    assert database.get_case(connection, case_id)["status"] == "new"
    assert len(database.get_history(connection, case_id)) == 1


@pytest.mark.parametrize("urgency", ["EMERGENCY", "NON EMERGENCY", "HAZARDOUS", None])
def test_other_work_cannot_skip_the_manager(connection, urgency):
    case_id = add(connection, urgency=urgency)
    assert database.change_status(connection, case_id, "approved", "x") == {
        "status": "approval_required"
    }
    assert database.get_case(connection, case_id)["status"] == "new"
    assert len(database.get_history(connection, case_id)) == 1


def test_immediate_emergency_skips_the_manager(connection):
    case_id = add(connection, urgency="IMMEDIATE EMERGENCY")
    move(connection, case_id, "approved")


@pytest.mark.parametrize("first_step", ["awaiting_approval", "needs_review"])
def test_other_work_can_be_approved_by_a_person(connection, first_step):
    case_id = add(connection, urgency="EMERGENCY")
    move(connection, case_id, first_step, "approved")


def test_case_changed_by_someone_else_is_a_conflict(connection, monkeypatch):
    case_id = add(connection)
    stale = database.get_case(connection, case_id)
    move(connection, case_id, "closed")
    # We read the case just before someone else closed it.
    with monkeypatch.context() as patch:
        patch.setattr(database, "get_case", lambda *args: stale)
        result = database.change_status(connection, case_id, "awaiting_approval", "x")
    assert result == {"status": "conflict"}
    assert database.get_case(connection, case_id)["status"] == "closed"
    assert [h["new_status"] for h in database.get_history(connection, case_id)] == ["new", "closed"]


def test_status_is_not_changed_if_its_history_fails(connection):
    case_id = add(connection)
    connection.execute("DROP TABLE history")
    with pytest.raises(sqlite3.OperationalError):
        database.change_status(connection, case_id, "closed", "x")
    assert database.get_case(connection, case_id)["status"] == "new"


def test_changes_are_still_there_after_reopening(tmp_path):
    path = tmp_path / "reopen.db"
    first = database.connect(path)
    database.create_tables(first)
    case_id = add(first)
    move(first, case_id, "closed")
    first.close()
    second = database.connect(path)
    assert database.get_case(second, case_id)["status"] == "closed"
    assert len(database.get_history(second, case_id)) == 2
    second.close()


# --- get_history -----------------------------------------------------------


def test_history_of_a_whole_repair_is_in_order(connection):
    case_id, other_id = add(connection), add(connection, source_id="m2")
    move(connection, case_id, "awaiting_approval", "approved")
    move(connection, other_id, "closed")
    move(connection, case_id, "scheduled", "fixed", "closed")
    steps = [h["new_status"] for h in database.get_history(connection, case_id)]
    assert steps == ["new", "awaiting_approval", "approved", "scheduled", "fixed", "closed"]


def test_history_of_a_missing_case_is_empty(connection):
    assert database.get_history(connection, 999) == []


# --- due_cases -------------------------------------------------------------

TO_FIXED = ("awaiting_approval", "approved", "scheduled", "fixed")


@pytest.mark.parametrize(
    "correct_by, certify_by, moves, next_deadline",
    [
        (date(2026, 12, 20), None, (), "2026-12-20"),  # already missed
        (date(2026, 12, 27), None, (), "2026-12-27"),  # right on the limit
        (date(2026, 12, 28), None, (), None),  # one day too far
        (date(2026, 12, 1), date(2026, 12, 26), TO_FIXED, "2026-12-26"),
        (date(2026, 12, 1), date(2026, 12, 28), TO_FIXED, None),
        (date(2026, 12, 28), date(2026, 12, 26), (), None),  # certify date waits for the fix
        (date(2026, 12, 20), date(2026, 12, 26), ("closed",), None),
        (None, None, (), None),
    ],
)
def test_due_cases(connection, correct_by, certify_by, moves, next_deadline):
    case_id = add(connection, correct_by=correct_by, certify_by=certify_by)
    move(connection, case_id, *moves)
    due = database.due_cases(connection, TODAY, 3)
    expected = (
        []
        if next_deadline is None
        else [{**database.get_case(connection, case_id), "next_deadline": next_deadline}]
    )
    assert due == expected


def test_due_cases_puts_the_most_urgent_first(connection):
    # Created out of order. The fixed case sorts by its certify date.
    late = add(connection, source_id="a", correct_by=date(2026, 12, 26))
    fixed = add(
        connection, source_id="b", correct_by=date(2026, 12, 1), certify_by=date(2026, 12, 25)
    )
    early = add(connection, source_id="c", correct_by=date(2026, 12, 20))
    move(connection, fixed, *TO_FIXED)
    due = database.due_cases(connection, TODAY, 3)
    assert [case["case_id"] for case in due] == [early, fixed, late]


# cases_for_message


def test_cases_for_message_are_in_issue_order(connection):
    second = add(connection, issue_number=2)
    first = add(connection, issue_number=1)
    cases = database.cases_for_message(connection, "tenant", "m1")
    assert [case["case_id"] for case in cases] == [first, second]
    assert cases[0] == database.get_case(connection, first)


def test_cases_for_message_leaves_out_other_messages_and_sources(connection):
    mine = add(connection)
    add(connection, source_id="m2")
    add(connection, source="city")
    assert [c["case_id"] for c in database.cases_for_message(connection, "tenant", "m1")] == [mine]
    assert database.cases_for_message(connection, "tenant", "unknown") == []


def test_find_cases_puts_emergencies_first_and_filters_by_status():
    conn = database.connect(":memory:")
    database.create_tables(conn)
    ids = {}
    for name, urgency in [
        ("tap", "NON EMERGENCY"),
        ("unknown", None),
        ("heat", "EMERGENCY"),
        ("gas", "IMMEDIATE EMERGENCY"),
        ("heat 2", "EMERGENCY"),
    ]:
        ids[name] = database.create_case(
            conn, {"source": "tenant", "source_id": name, "description": name, "urgency": urgency}
        )["case_id"]
    database.change_status(conn, ids["tap"], "closed", "test")
    names = lambda status=None: [case["description"] for case in database.find_cases(conn, status)]
    assert names() == ["gas", "heat", "heat 2", "tap", "unknown"]
    assert names("new") == ["gas", "heat", "heat 2", "unknown"]
    assert names("closed") == ["tap"]
    assert names("fixed") == []
    conn.close()


@pytest.mark.parametrize("setting", [None, "elsewhere.db"])
def test_the_server_can_choose_where_the_database_is(tmp_path, setting):
    """Run in its own process, because the setting is read when the app starts."""
    env = {key: value for key, value in os.environ.items() if key != "REPAIRS_DATABASE"}
    expected = database.PROJECT_DIR / "data" / "repairs.db"
    if setting:
        expected = tmp_path / setting
        env["REPAIRS_DATABASE"] = str(expected)
    code = "from repairs_desk.storage import database; from repairs_desk.auth import auth; from repairs_desk.deadlines import daily_check; print(database.DATABASE_FILE, auth.DATABASE_FILE, daily_check.DATABASE_FILE, sep='\\n')"
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=database.PROJECT_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == [str(expected)] * 3, result.stderr
