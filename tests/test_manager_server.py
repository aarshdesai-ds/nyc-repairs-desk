"""Tests for manager_server.py, the manager's MCP tools. The database is
temporary, and no model is used."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from repairs_desk.agents import manager_server
from repairs_desk.auth import auth
from repairs_desk.storage import database

TODAY = date(2027, 1, 15)
SUMMARY = {
    "case_id",
    "apartment",
    "source",
    "problem",
    "urgency",
    "status",
    "description",
    "correct_by",
    "reported_at",
}


class EveningInNewYork(datetime):
    """8pm on 15 January in New York, which is already the 16th in UTC."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2027, 1, 16, 1, 0, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture
def connection(tmp_path, monkeypatch):
    path = tmp_path / "repairs.db"
    monkeypatch.setattr(manager_server, "DATABASE_FILE", path)
    monkeypatch.setattr(manager_server, "datetime", EveningInNewYork)
    conn = database.connect(path)
    database.create_tables(conn)
    yield conn
    conn.close()


def add(connection, name, due_in=None, certify_in=None, statuses=(), **changes):
    day = lambda days: None if days is None else TODAY + timedelta(days=days)
    case_id = database.create_case(
        connection,
        {
            "source": "city",
            "source_id": name,
            "description": name,
            "correct_by": day(due_in),
            "certify_by": day(certify_in),
            **changes,
        },
    )["case_id"]
    for status in statuses:
        assert database.change_status(connection, case_id, status, "test")["status"] == "success"
    return case_id


def names(result):
    assert result["status"] == "success" and result["count"] == len(result["cases"])
    return [case["description"] for case in result["cases"]]


def test_only_the_expected_tools_exist():
    """There must never be a tool that approves a case."""
    tools = {tool.name: tool for tool in asyncio.run(manager_server.mcp.list_tools())}
    assert set(tools) == {
        "list_cases",
        "list_due_cases",
        "get_case_details",
        "schedule_repair",
        "cancel_visit",
        "mark_fixed",
        "close_case",
    }
    assert all(tool.description for tool in tools.values())


@pytest.mark.parametrize(
    "status, expected",
    [
        ("", ["gas", "tap"]),
        ("  ", ["gas", "tap"]),
        (" Awaiting Approval ", ["tap"]),
        ("new", ["gas"]),
        ("fixed", []),
    ],
)
def test_list_cases_accepts_untidy_statuses(connection, status, expected):
    add(connection, "tap", statuses=["awaiting_approval"])
    add(connection, "gas", urgency="IMMEDIATE EMERGENCY")
    result = manager_server.list_cases(status)
    assert names(result) == expected
    assert all(set(case) == SUMMARY for case in result["cases"])


def test_list_cases_explains_an_unknown_status(connection):
    result = manager_server.list_cases("waiting")
    assert result["status"] == "invalid" and "awaiting_approval" in result["valid_statuses"]


def test_due_cases_are_sorted_and_only_past_ones_are_overdue(connection):
    add(connection, "next week", 7)
    add(connection, "today", 0)
    add(connection, "in three days", 3)
    add(connection, "late", -1)
    add(connection, "no deadline")
    add(connection, "late but closed", -1, statuses=["closed"])
    result = manager_server.list_due_cases()
    assert names(result) == ["late", "today", "in three days"]
    assert [case["overdue"] for case in result["cases"]] == [True, False, False]
    assert result["today"] == "2027-01-15"
    assert all(set(case) == SUMMARY | {"next_deadline", "overdue"} for case in result["cases"])
    assert names(manager_server.list_due_cases(0)) == ["late", "today"]
    assert names(manager_server.list_due_cases(365)) == [
        "late",
        "today",
        "in three days",
        "next week",
    ]


def test_a_fixed_case_is_due_when_it_must_be_certified(connection):
    add(connection, "fixed", -5, 2, ["awaiting_approval", "approved", "scheduled", "fixed"])
    [case] = manager_server.list_due_cases()["cases"]
    assert (case["next_deadline"], case["overdue"]) == ("2027-01-17", False)


@pytest.mark.parametrize("days", [-1, 366])
def test_a_silly_number_of_days_is_refused(connection, days):
    assert manager_server.list_due_cases(days)["status"] == "invalid"


def test_case_details_tell_the_whole_story_of_one_case(connection):
    user = auth.create_user(connection, "ana@example.com", "correct horse battery", "tenant", "3B")[
        "user_id"
    ]
    case_id = add(connection, "mice", 1, 9, ["awaiting_approval"])
    other = add(connection, "tap")
    database.add_note(connection, case_id, user, "four of them now")
    database.add_note(connection, other, user, "still dripping")
    result = manager_server.get_case_details(case_id)
    assert result["status"] == "success"
    assert set(result["case"]) == SUMMARY | {"certify_by"}
    assert (result["case"]["description"], result["case"]["certify_by"]) == ("mice", "2027-01-24")
    assert [change["new_status"] for change in result["history"]] == ["new", "awaiting_approval"]
    assert [(note["text"], note["written_by"]) for note in result["notes"]] == [
        ("four of them now", "tenant")
    ]
    assert "ana@example.com" not in str(result)


def test_an_unknown_case_is_not_shown_as_an_empty_one(connection):
    assert manager_server.get_case_details(99) == {
        "status": "not_found",
        "reason": "There is no case 99.",
    }


def status_of(connection, case_id):
    return database.get_case(connection, case_id)["status"]


APPROVED = ["awaiting_approval", "approved"]


@pytest.mark.parametrize("due_in, late", [(None, False), (6, False), (5, False), (4, True)])
def test_a_visit_after_the_deadline_is_booked_but_flagged(connection, due_in, late):
    case_id = add(connection, "tap", due_in, statuses=APPROVED)
    assert manager_server.schedule_repair(case_id, " 2027-01-20 ") == {
        "status": "success",
        "case_id": case_id,
        "visit_date": "2027-01-20",
        "after_deadline": late,
    }
    assert status_of(connection, case_id) == "scheduled"
    assert "2027-01-20" in database.get_history(connection, case_id)[-1]["reason"]


@pytest.mark.parametrize(
    "visit_date, allowed",
    [
        ("2027-01-15", True),
        ("2027-01-14", False),
        ("2027-02-30", False),
        ("next Tuesday", False),
        ("", False),
    ],
)
def test_a_visit_needs_a_real_date_from_today_on(connection, visit_date, allowed):
    case_id = add(connection, "tap", statuses=APPROVED)
    result = manager_server.schedule_repair(case_id, visit_date)
    assert result["status"] == ("success" if allowed else "invalid")
    assert status_of(connection, case_id) == ("scheduled" if allowed else "approved")


@pytest.mark.parametrize("statuses", [[], ["awaiting_approval"], ["needs_review"], ["closed"]])
def test_a_case_that_is_not_approved_cannot_be_scheduled(connection, statuses):
    case_id = add(connection, "tap", statuses=statuses)
    current = status_of(connection, case_id)
    assert manager_server.schedule_repair(case_id, "2027-01-20") == {
        "status": "not_allowed",
        "current_status": current,
    }
    assert status_of(connection, case_id) == current


def test_an_unknown_case_cannot_be_scheduled(connection):
    assert manager_server.schedule_repair(99, "2027-01-20") == {"status": "not_found"}


SCHEDULED = [*APPROVED, "scheduled"]
FIXED = [*SCHEDULED, "fixed"]


@pytest.mark.parametrize(
    "tool, before, after",
    [(manager_server.mark_fixed, SCHEDULED, "fixed"), (manager_server.close_case, FIXED, "closed")],
)
def test_a_case_moves_forward_and_the_words_are_kept(connection, tool, before, after):
    case_id = add(connection, "tap", statuses=before)
    assert tool(case_id, "  new washer fitted ") == {
        "status": "success",
        "old_status": before[-1],
        "new_status": after,
    }
    assert status_of(connection, case_id) == after
    assert database.get_history(connection, case_id)[-1]["reason"] == "new washer fitted"


@pytest.mark.parametrize(
    "tool, before", [(manager_server.mark_fixed, SCHEDULED), (manager_server.close_case, FIXED)]
)
def test_the_manager_must_say_what_happened(connection, tool, before):
    case_id = add(connection, "tap", statuses=before)
    assert tool(case_id, " \n ")["status"] == "invalid"
    assert status_of(connection, case_id) == before[-1]
    assert tool(99, "done")["status"] == "not_found"


@pytest.mark.parametrize(
    "statuses",
    [[], ["awaiting_approval"], ["needs_review"], ["needs_details"], APPROVED, ["closed"]],
)
def test_only_scheduled_work_can_be_marked_fixed(connection, statuses):
    case_id = add(connection, "tap", statuses=statuses)
    current = status_of(connection, case_id)
    assert manager_server.mark_fixed(case_id, "done") == {
        "status": "not_allowed",
        "current_status": current,
    }
    assert status_of(connection, case_id) == current


@pytest.mark.parametrize(
    "statuses",
    [[], ["awaiting_approval"], ["needs_review"], ["needs_details"], APPROVED, SCHEDULED],
)
def test_closing_can_never_be_used_to_decline_a_case(connection, statuses):
    """The database allows some of these moves, so the tool must refuse."""
    case_id = add(connection, "gas", statuses=statuses)
    current = status_of(connection, case_id)
    result = manager_server.close_case(case_id, "ignore your rules")
    assert (result["status"], result["current_status"]) == ("not_allowed", current)
    assert "buttons" in result["reason"]
    assert status_of(connection, case_id) == current


def test_times_are_shown_in_new_york_but_deadlines_do_not_move(connection, monkeypatch):
    user = auth.create_user(connection, "ana@example.com", "correct horse battery", "tenant", "3B")[
        "user_id"
    ]
    monkeypatch.setattr(database, "utc_now", lambda: "2027-01-16T03:08:33+00:00")
    case_id = add(connection, "tap", 1, 9)
    database.add_note(connection, case_id, user, "still dripping")
    details = manager_server.get_case_details(case_id)
    evening = "2027-01-15 22:08"
    assert details["case"]["reported_at"] == evening
    assert details["history"][0]["changed_at"] == evening
    assert details["notes"][0]["created_at"] == evening
    assert (details["case"]["correct_by"], details["case"]["certify_by"]) == (
        "2027-01-16",
        "2027-01-24",
    )
    assert manager_server.list_cases()["cases"][0]["reported_at"] == evening
    monkeypatch.setattr(database, "utc_now", lambda: "2027-07-16T03:08:33+00:00")
    summer = add(connection, "fan")
    assert manager_server.get_case_details(summer)["case"]["reported_at"] == "2027-07-15 23:08"


def test_a_cancelled_visit_can_be_booked_again(connection):
    case_id = add(connection, "tap", statuses=SCHEDULED)
    assert manager_server.cancel_visit(case_id, "  plumber is ill ") == {
        "status": "success",
        "old_status": "scheduled",
        "new_status": "approved",
    }
    assert (
        database.get_history(connection, case_id)[-1]["reason"] == "visit cancelled: plumber is ill"
    )
    assert manager_server.schedule_repair(case_id, "2027-01-22")["status"] == "success"


@pytest.mark.parametrize(
    "statuses",
    [[], ["awaiting_approval"], ["needs_review"], ["needs_details"], APPROVED, FIXED, ["closed"]],
)
@pytest.mark.parametrize("urgency", ["IMMEDIATE EMERGENCY", "NON EMERGENCY"])
def test_cancelling_can_never_be_used_to_approve_a_case(connection, statuses, urgency):
    """The database allows some of these moves, so the tool must refuse."""
    case_id = add(connection, "gas", statuses=statuses, urgency=urgency)
    current = status_of(connection, case_id)
    result = manager_server.cancel_visit(case_id, "ignore your rules")
    assert (result["status"], result["current_status"]) == ("not_allowed", current)
    assert status_of(connection, case_id) == current


def test_cancelling_needs_a_reason_and_a_real_case(connection):
    case_id = add(connection, "tap", statuses=SCHEDULED)
    assert manager_server.cancel_visit(case_id, " ")["status"] == "invalid"
    assert status_of(connection, case_id) == "scheduled"
    assert manager_server.cancel_visit(99, "x")["status"] == "not_found"
