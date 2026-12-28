"""Tests for api.py, on a temporary database."""

import asyncio
import re
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient

from repairs_desk.api import app as api
from repairs_desk.api import login_api
from repairs_desk.auth import auth
from repairs_desk.cases import approvals
from repairs_desk.deadlines.deadline_checks import check_deadlines
from repairs_desk.storage import database

PASSWORD = "correct horse battery"
OPEN_TO_ALL = {"/login", "/logout", "/me"}
FOR_TENANTS = {"/chat"}


@pytest.fixture
def connection(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(api, "DATABASE_FILE", path)
    monkeypatch.setattr(login_api, "DATABASE_FILE", path)
    monkeypatch.setattr(login_api, "_attempts", {})
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        auth.create_user(connection, "boss@example.com", PASSWORD, "manager")
        auth.create_user(connection, "ana@example.com", PASSWORD, "tenant", "3B")
        yield connection


def client_for(email=None):
    client = TestClient(api.app, base_url="https://testserver")
    if email:
        assert client.post("/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


@pytest.fixture
def manager(connection):
    return client_for("boss@example.com")


def add_case(connection, number, *statuses, urgency="NON EMERGENCY", **fields):
    case_id = database.create_case(
        connection,
        {
            "source": "tenant",
            "source_id": number,
            "description": f"case {number}",
            "apartment": "3B",
            "urgency": urgency,
            **fields,
        },
    )["case_id"]
    for status in statuses:
        assert (
            database.change_status(connection, case_id, status, f"to {status}")["status"]
            == "success"
        )
    return case_id


def test_every_endpoint_needs_the_right_login(connection):
    """This also covers endpoints added later."""
    endpoints = [
        (method.upper(), re.sub(r"{\w+}", "1", path))
        for path, methods in api.app.openapi()["paths"].items()
        if path not in OPEN_TO_ALL
        for method in methods
    ]
    assert ("GET", "/cases") in endpoints
    for_tenants = [e for e in endpoints if e[1] in FOR_TENANTS]
    for_managers = [e for e in endpoints if e[1] not in FOR_TENANTS]
    for email, refused, code in (
        (None, endpoints, 401),
        ("ana@example.com", for_managers, 403),
        ("boss@example.com", for_tenants, 403),
    ):
        client = client_for(email)
        assert {(m, p): client.request(m, p).status_code for m, p in refused} == dict.fromkeys(
            refused, code
        )


def test_cases_are_listed_with_emergencies_first(connection, manager, monkeypatch):
    assert manager.get("/cases").json() == {"count": 0, "cases": []}
    with monkeypatch.context() as patch:
        patch.setattr(database, "utc_now", lambda: "2027-01-16T03:08:33+00:00")
        waiting = add_case(connection, "1", "awaiting_approval")
        gas = add_case(connection, "2", "needs_review", urgency="IMMEDIATE EMERGENCY")
    body = manager.get("/cases").json()
    assert (body["count"], [case["case_id"] for case in body["cases"]]) == (2, [gas, waiting])
    assert {case[key] for case in body["cases"] for key in ("created_at", "updated_at")} == {
        "2027-01-15 22:08"
    }
    only = manager.get("/cases", params={"status": "awaiting_approval"}).json()
    assert [case["case_id"] for case in only["cases"]] == [waiting]


def test_an_unknown_status_is_refused(manager):
    response = manager.get("/cases", params={"status": "nonsense"})
    assert (response.status_code, response.json()) == (400, {"detail": "There is no such status."})


def test_one_case_comes_with_its_history_and_notes(connection, manager, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(database, "utc_now", lambda: "2027-01-16T03:08:33+00:00")
        case_id = add_case(connection, "1", "awaiting_approval", correct_by=date(2027, 1, 20))
        other = add_case(connection, "2")
        database.add_note(connection, case_id, 2, "still broken")
        database.add_note(connection, other, 2, "not this one")
    body = manager.get(f"/cases/{case_id}").json()
    evening = "2027-01-15 22:08"
    assert (
        body["case"]["description"],
        body["case"]["created_at"],
        body["case"]["updated_at"],
    ) == ("case 1", evening, evening)
    assert body["case"]["correct_by"] == "2027-01-20", "a deadline has no time, so it must not move"
    assert [(h["new_status"], h["changed_at"]) for h in body["history"]] == [
        ("new", evening),
        ("awaiting_approval", evening),
    ]
    assert [(n["text"], n["written_by"], n["created_at"]) for n in body["notes"]] == [
        ("still broken", "tenant", evening)
    ]


def test_a_case_that_does_not_exist(manager):
    response = manager.get("/cases/999")
    assert (response.status_code, response.json()) == (404, {"detail": "There is no such case."})
    assert manager.get("/cases/hello").status_code == 422


STALE = {"detail": "This case is no longer waiting. Refresh the page to see what changed."}


def test_approving_a_case_works_once_and_records_who(connection, manager):
    case_id = add_case(connection, "1", "awaiting_approval")
    response = manager.post(f"/cases/{case_id}/approve")
    assert (response.status_code, response.json()) == (
        200,
        {"status": "success", "old_status": "awaiting_approval", "new_status": "approved"},
    )
    again = manager.post(f"/cases/{case_id}/approve")
    assert (again.status_code, again.json()) == (409, STALE)
    assert [h["reason"] for h in database.get_history(connection, case_id)][
        -1
    ] == "approved by manager 1"
    assert len(database.get_history(connection, case_id)) == 3


def test_an_old_page_cannot_undo_a_booked_visit(connection, manager):
    case_id = add_case(connection, "1", "awaiting_approval", "approved", "scheduled")
    assert manager.post(f"/cases/{case_id}/approve").status_code == 409
    assert database.get_case(connection, case_id)["status"] == "scheduled"


def test_opening_the_approve_address_changes_nothing(connection, manager):
    case_id = add_case(connection, "1", "awaiting_approval")
    assert manager.get(f"/cases/{case_id}/approve").status_code == 405
    assert database.get_case(connection, case_id)["status"] == "awaiting_approval"
    assert manager.post("/cases/999/approve").status_code == 404


@pytest.mark.parametrize(
    "result, code, detail",
    [
        ({"status": "not_found"}, 404, "There is no such case."),
        ({"status": "invalid", "reason": "Say why."}, 400, "Say why."),
        ({"status": "not_allowed", "current_status": "closed"}, 409, STALE["detail"]),
        ({"status": "conflict"}, 409, STALE["detail"]),
    ],
)
def test_each_problem_gets_its_own_error(result, code, detail):
    with pytest.raises(api.HTTPException) as error:
        api.finish(result)
    assert (error.value.status_code, error.value.detail) == (code, detail)


def test_declining_needs_a_reason_that_the_tenant_can_see(connection, manager):
    case_id = add_case(connection, "1", "awaiting_approval")
    decline = lambda body: manager.post(f"/cases/{case_id}/decline", json=body)
    blank = decline({"reason": "  "})
    assert (blank.status_code, blank.json()) == (
        400,
        {"detail": "Please say why this case is declined."},
    )
    assert [
        decline(body).status_code for body in ({}, {"reason": None}, {"reason": "x" * 501})
    ] == [422] * 3
    assert database.get_case(connection, case_id)["status"] == "awaiting_approval"

    assert decline({"reason": " Same as case 2: the lock "}).json() == {
        "status": "success",
        "old_status": "awaiting_approval",
        "new_status": "closed",
    }
    history = database.get_history(connection, case_id)
    assert history[-1]["reason"] == "declined by manager 1: Same as case 2: the lock"
    assert approvals.decline_reason(history) == "Same as case 2: the lock"
    again = decline({"reason": "again"})
    assert (again.status_code, again.json()) == (409, STALE)
    assert manager.post("/cases/999/decline", json={"reason": "x"}).status_code == 404


def test_the_page_cannot_choose_who_declined(connection, manager):
    case_id = add_case(connection, "1", "needs_review")
    manager.post(
        f"/cases/{case_id}/decline?user_id=2",
        json={"reason": "x", "user_id": 2, "user": {"user_id": 2}},
    )
    assert database.get_history(connection, case_id)[-1]["reason"] == "declined by manager 1: x"


def test_a_manager_is_told_why_a_city_case_cannot_be_declined(connection, manager):
    case_id = add_case(connection, "1", "awaiting_approval", source="city")
    answer = manager.post(f"/cases/{case_id}/decline", json={"reason": "too expensive"})
    assert (answer.status_code, answer.json()) == (
        400,
        {"detail": "The city requires this repair, so it can't be declined."},
    )
    assert database.get_case(connection, case_id)["status"] == "awaiting_approval"


def test_reminders_are_listed_until_the_work_is_done(connection, manager, monkeypatch):
    assert manager.get("/reminders").json() == {"count": 0, "reminders": []}
    case_id = add_case(
        connection, "1", "awaiting_approval", source="city", correct_by=date(2027, 1, 20)
    )
    with monkeypatch.context() as patch:
        patch.setattr(database, "utc_now", lambda: "2027-01-19T03:08:33+00:00")
        check_deadlines(connection, date(2027, 1, 18))
    assert manager.get("/reminders").json() == {
        "count": 1,
        "reminders": [
            {
                "case_id": case_id,
                "apartment": "3B",
                "description": "case 1",
                "status": "awaiting_approval",
                "kind": "due_soon",
                "deadline": "2027-01-20",
                "created_at": "2027-01-18 22:08",
            }
        ],
    }
    database.change_status(connection, case_id, "closed", "the city closed it")
    assert manager.get("/reminders").json()["count"] == 0


def test_the_deadline_check_runs_for_as_long_as_the_app(monkeypatch):
    seen = []

    async def check():
        seen.append("started")
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            seen.append("stopped")
            raise

    monkeypatch.setattr(api, "check_every_hour", check)
    with TestClient(api.app) as client:
        assert client.get("/").status_code == 200
        assert seen == ["started"]
    assert seen == ["started", "stopped"]
