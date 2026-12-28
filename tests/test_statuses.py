"""Tests for statuses.py, the rules for how a case may move."""

import pytest

from repairs_desk.cases.statuses import ALLOWED_MOVES, can_move

EXPECTED_MOVES = {
    ("new", "needs_details"),
    ("new", "needs_review"),
    ("new", "awaiting_approval"),
    ("new", "approved"),
    ("new", "closed"),
    ("needs_details", "new"),
    ("needs_details", "closed"),
    ("needs_review", "awaiting_approval"),
    ("needs_review", "approved"),
    ("needs_review", "closed"),
    ("awaiting_approval", "approved"),
    ("awaiting_approval", "closed"),
    ("approved", "scheduled"),
    ("approved", "closed"),
    ("scheduled", "fixed"),
    ("scheduled", "approved"),
    ("fixed", "closed"),
    ("fixed", "approved"),
}


def test_every_pair_of_statuses():
    allowed = {(a, b) for a in ALLOWED_MOVES for b in ALLOWED_MOVES if can_move(a, b)}
    assert allowed == EXPECTED_MOVES


@pytest.mark.parametrize("current, new", [("banana", "new"), ("new", "banana"), (None, "new")])
def test_unknown_statuses_are_refused(current, new):
    assert can_move(current, new) is False


def test_every_move_leads_to_a_real_status():
    assert set().union(*ALLOWED_MOVES.values()) <= set(ALLOWED_MOVES)
