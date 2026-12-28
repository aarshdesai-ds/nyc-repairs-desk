"""Tests for approvals.py."""

from contextlib import closing

import pytest

from repairs_desk.cases import approvals
from repairs_desk.cases.statuses import ALLOWED_MOVES
from repairs_desk.storage import database

# How to reach each status from "new".
PATHS = {
    "new": [],
    "needs_details": ["needs_details"],
    "needs_review": ["needs_review"],
    "awaiting_approval": ["awaiting_approval"],
    "approved": ["awaiting_approval", "approved"],
    "scheduled": ["awaiting_approval", "approved", "scheduled"],
    "fixed": ["awaiting_approval", "approved", "scheduled", "fixed"],
    "closed": ["closed"],
}


@pytest.fixture
def connection():
    with closing(database.connect(":memory:")) as connection:
        database.create_tables(connection)
        yield connection


def add_case(connection, status, urgency="NON EMERGENCY", source="tenant"):
    case_id = database.create_case(
        connection,
        {
            "source": source,
            "source_id": status,
            "description": "x",
            "apartment": "3B",
            "urgency": urgency,
        },
    )["case_id"]
    for step in PATHS[status]:
        assert database.change_status(connection, case_id, step, "test")["status"] == "success"
    return case_id


def test_every_status_is_covered():
    assert set(PATHS) == set(ALLOWED_MOVES)


@pytest.mark.parametrize("status", ["awaiting_approval", "needs_review"])
def test_a_waiting_case_can_be_approved_once(connection, status):
    case_id = add_case(connection, status)
    assert approvals.approve_case(connection, case_id, 7) == {
        "status": "success",
        "old_status": status,
        "new_status": "approved",
    }
    assert database.get_history(connection, case_id)[-1]["reason"] == "approved by manager 7"
    assert approvals.approve_case(connection, case_id, 7) == {
        "status": "not_allowed",
        "current_status": "approved",
    }


@pytest.mark.parametrize("urgency", ["NON EMERGENCY", "IMMEDIATE EMERGENCY"])
@pytest.mark.parametrize("status", sorted(set(PATHS) - {"awaiting_approval", "needs_review"}))
def test_nothing_else_can_be_approved(connection, status, urgency):
    """The database allows some of these moves, such as undoing a visit."""
    case_id = add_case(connection, status, urgency)
    before = database.get_history(connection, case_id)
    assert approvals.approve_case(connection, case_id, 7) == {
        "status": "not_allowed",
        "current_status": status,
    }
    assert database.get_history(connection, case_id) == before


def test_approving_a_case_that_does_not_exist(connection):
    assert approvals.approve_case(connection, 99, 7) == {"status": "not_found"}


@pytest.mark.parametrize("status", ["awaiting_approval", "needs_review"])
def test_a_waiting_case_can_be_declined_with_a_reason(connection, status):
    case_id = add_case(connection, status)
    for blank in ("", "  \n"):
        assert approvals.decline_case(connection, case_id, 7, blank)["status"] == "invalid"
    assert database.get_case(connection, case_id)["status"] == status
    assert approvals.decline_case(connection, case_id, 7, " same as case 1: mice ") == {
        "status": "success",
        "old_status": status,
        "new_status": "closed",
    }
    assert (
        database.get_history(connection, case_id)[-1]["reason"]
        == "declined by manager 7: same as case 1: mice"
    )
    assert approvals.decline_case(connection, case_id, 7, "again") == {
        "status": "not_allowed",
        "current_status": "closed",
    }


@pytest.mark.parametrize("status", sorted(set(PATHS) - {"awaiting_approval", "needs_review"}))
def test_nothing_else_can_be_declined(connection, status):
    case_id = add_case(connection, status)
    before = database.get_history(connection, case_id)
    assert approvals.decline_case(connection, case_id, 7, "x") == {
        "status": "not_allowed",
        "current_status": status,
    }
    assert database.get_history(connection, case_id) == before


def test_declining_a_case_that_does_not_exist(connection):
    assert approvals.decline_case(connection, 99, 7, "x") == {"status": "not_found"}


def test_the_reason_for_declining_can_be_found_again(connection):
    case_id = add_case(connection, "needs_review")
    assert approvals.decline_reason(database.get_history(connection, case_id)) == ""
    approvals.decline_case(connection, case_id, 7, "same as case 1: mice")
    assert (
        approvals.decline_reason(database.get_history(connection, case_id))
        == "same as case 1: mice"
    )


@pytest.mark.parametrize(
    "reasons",
    [
        [],
        ["case created"],
        ["case created", "tenant says: it works"],
        ["case created", "replaced by case 5 after the tenant added details"],
        ["declined by manager 7: x", "something later"],
    ],
)
def test_other_cases_have_no_reason_for_declining(reasons):
    assert approvals.decline_reason([{"reason": reason} for reason in reasons]) == ""


# ---------- cases from the city ----------


@pytest.mark.parametrize("status", ["awaiting_approval", "needs_review"])
def test_a_city_case_cannot_be_declined(connection, status):
    case_id = add_case(connection, status, source="city")
    before = database.get_history(connection, case_id)
    assert approvals.decline_case(connection, case_id, 7, "too expensive") == {
        "status": "invalid",
        "reason": "The city requires this repair, so it can't be declined.",
    }
    assert database.get_case(connection, case_id)["status"] == status
    assert database.get_history(connection, case_id) == before


def test_a_city_case_can_still_be_approved(connection):
    case_id = add_case(connection, "awaiting_approval", source="city")
    assert approvals.approve_case(connection, case_id, 7)["status"] == "success"


def test_a_city_case_that_moved_on_says_so(connection):
    case_id = add_case(connection, "approved", source="city")
    assert approvals.decline_case(connection, case_id, 7, "x") == {
        "status": "not_allowed",
        "current_status": "approved",
    }
