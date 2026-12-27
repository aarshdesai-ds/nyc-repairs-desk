"""Tests for manager_server.py, the manager's MCP tools. The database is
temporary, and no model is used."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

import database
import manager_server

TODAY = date(2027, 1, 15)
SUMMARY = {"case_id", "apartment", "source", "problem", "urgency", "status",
           "description", "correct_by", "reported_at"}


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
    case_id = database.create_case(connection, {
        "source": "city", "source_id": name, "description": name,
        "correct_by": day(due_in), "certify_by": day(certify_in), **changes})["case_id"]
    for status in statuses:
        assert database.change_status(connection, case_id, status, "test")["status"] == "success"
    return case_id


def names(result):
    assert result["status"] == "success" and result["count"] == len(result["cases"])
    return [case["description"] for case in result["cases"]]


def test_only_the_expected_tools_exist():
    """There must never be a tool that approves a case."""
    tools = {tool.name: tool for tool in asyncio.run(manager_server.mcp.list_tools())}
    assert set(tools) == {"list_cases", "list_due_cases"}
    assert all(tool.description for tool in tools.values())


@pytest.mark.parametrize("status, expected", [
    ("", ["gas", "tap"]), ("  ", ["gas", "tap"]), (" Awaiting Approval ", ["tap"]), ("new", ["gas"]), ("fixed", [])])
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
    assert names(manager_server.list_due_cases(365)) == ["late", "today", "in three days", "next week"]


def test_a_fixed_case_is_due_when_it_must_be_certified(connection):
    add(connection, "fixed", -5, 2, ["awaiting_approval", "approved", "scheduled", "fixed"])
    [case] = manager_server.list_due_cases()["cases"]
    assert (case["next_deadline"], case["overdue"]) == ("2027-01-17", False)


@pytest.mark.parametrize("days", [-1, 366])
def test_a_silly_number_of_days_is_refused(connection, days):
    assert manager_server.list_due_cases(days)["status"] == "invalid"
