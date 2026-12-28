"""Tests for api.py, on a temporary database."""

import re
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import api
import auth
import database
import login_api

PASSWORD = "correct horse battery"
OPEN_TO_ALL = {"/login", "/logout", "/me"}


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
    case_id = database.create_case(connection, {
        "source": "tenant", "source_id": number, "description": f"case {number}", "apartment": "3B",
        "urgency": urgency, **fields})["case_id"]
    for status in statuses:
        assert database.change_status(connection, case_id, status, f"to {status}")["status"] == "success"
    return case_id


def test_every_endpoint_needs_a_manager(connection):
    """This also covers endpoints added later."""
    endpoints = [(method.upper(), re.sub(r"{\w+}", "1", path))
                 for path, methods in api.app.openapi()["paths"].items() if path not in OPEN_TO_ALL for method in methods]
    assert ("GET", "/cases") in endpoints
    for email, code in ((None, 401), ("ana@example.com", 403)):
        client = client_for(email)
        assert {(m, p): client.request(m, p).status_code for m, p in endpoints} == dict.fromkeys(endpoints, code)


def test_cases_are_listed_with_emergencies_first(connection, manager, monkeypatch):
    assert manager.get("/cases").json() == {"count": 0, "cases": []}
    with monkeypatch.context() as patch:
        patch.setattr(database, "utc_now", lambda: "2027-01-16T03:08:33+00:00")
        waiting = add_case(connection, "1", "awaiting_approval")
        gas = add_case(connection, "2", "needs_review", urgency="IMMEDIATE EMERGENCY")
    body = manager.get("/cases").json()
    assert (body["count"], [case["case_id"] for case in body["cases"]]) == (2, [gas, waiting])
    assert {case[key] for case in body["cases"] for key in ("created_at", "updated_at")} == {"2027-01-15 22:08"}
    only = manager.get("/cases", params={"status": "awaiting_approval"}).json()
    assert [case["case_id"] for case in only["cases"]] == [waiting]


def test_an_unknown_status_is_refused(manager):
    response = manager.get("/cases", params={"status": "nonsense"})
    assert (response.status_code, response.json()) == (400, {"detail": "There is no such status."})
