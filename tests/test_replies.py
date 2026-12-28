"""Tests for replies.py, the fixed text sent back to tenants."""

import pytest

from repairs_desk.cases import replies
from repairs_desk.cases.statuses import ALLOWED_MOVES


def case(case_id=1, status="awaiting_approval", urgency="NON EMERGENCY", problem_code="MICE"):
    return {"case_id": case_id, "status": status, "urgency": urgency, "problem_code": problem_code}


GAS = case(7, "needs_review", "IMMEDIATE EMERGENCY", None)


def test_no_cases():
    assert replies.build_reply([]) == replies.NO_CASE_TEXT


def test_one_line_per_case():
    assert replies.build_reply([case(1), case(2, "approved")]) == (
        "Case 1: The manager will review it.\n"
        "Case 2: It has been approved. We will arrange the repair."
    )


def test_safety_text_comes_first_even_if_the_danger_is_last():
    lines = replies.build_reply([case(1), GAS]).split("\n")
    assert lines[0] == replies.SAFETY_TEXT
    assert len(lines) == 3


@pytest.mark.parametrize(
    "other",
    [
        case(status="approved", urgency="IMMEDIATE EMERGENCY", problem_code="SCALDING HOT WATER"),
        case(status="needs_details", urgency=None, problem_code=None),
    ],
)
def test_no_safety_text_for_other_cases(other):
    assert replies.SAFETY_TEXT not in replies.build_reply([other])


def test_every_review_mentions_911():
    """When the model fails, nobody has checked the message for danger yet."""
    assert "911" in replies.build_reply(
        [case(status="needs_review", urgency=None, problem_code=None)]
    )


@pytest.mark.parametrize("status", sorted(ALLOWED_MOVES))
def test_every_status_has_a_reply(status):
    assert len(replies.build_reply([case(status=status)])) > len("Case 1: ")
