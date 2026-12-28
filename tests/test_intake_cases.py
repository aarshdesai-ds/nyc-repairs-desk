"""Tests for intake_cases.py, which turns the agent's answer into cases."""

import pytest

from repairs_desk.cases import intake_cases as ic
from repairs_desk.storage import database

MICE, LEAK, SCALD = "PESTS | MICE | SEEN", "WATER | LEAK | SLOW", "WATER | HOT | SCALDING"
CATALOG = {MICE: "NON EMERGENCY", LEAK: "EMERGENCY", SCALD: "IMMEDIATE EMERGENCY"}
MESSAGE = {"source_id": "msg-1", "apartment": "3B", "text": "  Help, mice! "}
BASE = {
    "source": "tenant",
    "source_id": "msg-1",
    "apartment": "3B",
    "description": "  Help, mice! ",
}


def plan(problems=(), needs_details=False, special="none"):
    result = {"problems": list(problems), "needs_details": needs_details, "special": special}
    return ic.plan_cases(MESSAGE, result, CATALOG)


def summary(plans):
    return [(p["case"]["issue_number"], p["next_status"], p["case"].get("urgency")) for p in plans]


@pytest.fixture
def connection():
    conn = database.connect(":memory:")
    database.create_tables(conn)
    yield conn
    conn.close()


# make_case


def test_a_known_problem_becomes_a_full_case():
    assert ic.make_case(MESSAGE, 2, MICE, CATALOG) == {
        "case": {
            **BASE,
            "issue_number": 2,
            "major_category": "PESTS",
            "minor_category": "MICE",
            "problem_code": "SEEN",
            "urgency": "NON EMERGENCY",
        },
        "next_status": "awaiting_approval",
        "reason": "waiting for the manager",
    }


@pytest.mark.parametrize(
    "problem, status",
    [(MICE, "awaiting_approval"), (LEAK, "awaiting_approval"), (SCALD, "approved")],
)
def test_only_immediate_emergencies_skip_the_manager(problem, status):
    assert ic.make_case(MESSAGE, 1, problem, CATALOG)["next_status"] == status


@pytest.mark.parametrize("problem", ["MADE | UP | LABEL", "ONE PART", ""])
def test_an_invented_label_goes_to_a_person(problem):
    plan = ic.make_case(MESSAGE, 1, problem, CATALOG)
    assert plan["next_status"] == "needs_review"
    assert plan["case"] == {**BASE, "issue_number": 1}


# plan_cases


def test_each_problem_gets_its_own_numbered_case():
    assert summary(plan([MICE, SCALD])) == [
        (1, "awaiting_approval", "NON EMERGENCY"),
        (2, "approved", "IMMEDIATE EMERGENCY"),
    ]


def test_a_repeated_label_is_one_case_and_leaves_no_gap():
    assert summary(plan([MICE, MICE, SCALD])) == [
        (1, "awaiting_approval", "NON EMERGENCY"),
        (2, "approved", "IMMEDIATE EMERGENCY"),
    ]


def test_an_emergency_is_kept_when_details_are_missing():
    assert summary(plan([SCALD], needs_details=True)) == [
        (1, "approved", "IMMEDIATE EMERGENCY"),
        (2, "needs_details", None),
    ]


def test_a_danger_goes_to_a_person_as_an_emergency():
    assert summary(plan(special="danger_not_listed")) == [
        (1, "needs_review", "IMMEDIATE EMERGENCY")
    ]


def test_a_danger_is_kept_beside_other_problems():
    assert summary(plan([MICE], needs_details=True, special="danger_not_listed")) == [
        (1, "awaiting_approval", "NON EMERGENCY"),
        (2, "needs_review", "IMMEDIATE EMERGENCY"),
        (3, "needs_details", None),
    ]


def test_not_a_repair_needs_no_case():
    assert plan(special="not_a_repair") == []


def test_an_answer_with_nothing_in_it_goes_to_a_person():
    [only] = plan()
    assert only["next_status"] == "needs_review"
    assert only["reason"] == "the agent found nothing to act on"
    assert only["case"] == {**BASE, "issue_number": 1}


# save_cases


def test_saved_cases_have_their_first_status_and_reason(connection):
    saved = ic.save_cases(connection, plan([MICE, SCALD]))
    assert [c["status"] for c in saved] == ["awaiting_approval", "approved"]
    history = database.get_history(connection, saved[1]["case_id"])
    assert [(h["new_status"], h["reason"]) for h in history] == [
        ("new", "case created"),
        ("approved", "immediate emergency, no approval needed"),
    ]


def test_every_kind_of_plan_can_be_saved(connection):
    plans = plan([MICE, "MADE | UP | LABEL"], needs_details=True, special="danger_not_listed")
    assert [c["status"] for c in ic.save_cases(connection, plans)] == [
        "awaiting_approval",
        "needs_review",
        "needs_review",
        "needs_details",
    ]


def test_saving_twice_changes_nothing(connection):
    first = ic.save_cases(connection, plan([MICE, SCALD]))
    assert ic.save_cases(connection, plan([MICE, SCALD])) == first
    assert [len(database.get_history(connection, c["case_id"])) for c in first] == [2, 2]


def test_a_case_that_moved_on_is_left_alone(connection):
    [case] = ic.save_cases(connection, plan([MICE]))
    database.change_status(connection, case["case_id"], "approved", "the manager approved it")
    [again] = ic.save_cases(connection, plan([MICE]))
    assert again["status"] == "approved"
    assert len(database.get_history(connection, case["case_id"])) == 3


def test_a_booked_emergency_is_not_moved_back_to_approved(connection):
    """scheduled -> approved is an allowed move, so only the "new" check stops it."""
    [case] = ic.save_cases(connection, plan([SCALD]))
    database.change_status(connection, case["case_id"], "scheduled", "plumber booked")
    assert ic.save_cases(connection, plan([SCALD]))[0]["status"] == "scheduled"


def test_a_case_stuck_at_new_after_a_crash_is_moved(connection):
    plans = plan([SCALD])
    database.create_case(connection, plans[0]["case"])
    assert ic.save_cases(connection, plans)[0]["status"] == "approved"


def test_no_plans_save_nothing(connection):
    assert ic.save_cases(connection, []) == []
