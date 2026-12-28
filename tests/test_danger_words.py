"""Tests for the danger safety net in intake_cases.py."""

import pytest

from repairs_desk.cases.intake_cases import mentions_danger, plan_cases


@pytest.mark.parametrize(
    "text",
    [
        "There is SMOKE in the hall",
        "something is\n burning",
        "I can smell   gas",
        "It smells like\ngas in here",
        "The smoke detector keeps going off",
        "Smoke detector is broken and there is smoke",
        "The outlet sparks",
        "smells of rotten eggs",
        "the carbon monoxide alarm is beeping",
    ],
)
def test_danger_words_are_found(text):
    assert mentions_danger(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "The sink is blocked",
        "My smoke   detector is broken",
        "SMOKE ALARM missing",
        "No carbon monoxide detector",
        "Rust on fire escape",
        "Both smoke detector and fire escape need work",
    ],
)
def test_ordinary_repairs_are_not_danger(text):
    assert mentions_danger(text) is False


OUTLET, BLACKOUT = (
    "ELECTRIC | OUTLET/SWITCH | DEFECTIVE",
    "ELECTRIC | POWER OUTAGE | ENTIRE APARTMENT",
)
CATALOG = {OUTLET: "NON EMERGENCY", BLACKOUT: "IMMEDIATE EMERGENCY"}
DANGER = "the message mentions a possible danger, so a person must read it"


@pytest.mark.parametrize(
    "text, problems, details, special, expected",
    [
        ("smoke from the outlet", [OUTLET], False, "none", [("needs_review", DANGER)]),
        ("smoke, and it broke again", [OUTLET], True, "none", [("needs_review", DANGER)] * 2),
        (
            "smoke, and no power",
            [BLACKOUT, OUTLET],
            False,
            "none",
            [("approved", "immediate emergency, no approval needed"), ("needs_review", DANGER)],
        ),
        ("cigarette smoke again", [], False, "not_a_repair", [("needs_review", DANGER)]),
        (
            "smoke in the hall",
            [],
            False,
            "danger_not_listed",
            [("needs_review", "possible gas leak, fire or carbon monoxide")],
        ),
        (
            "the outlet is dead",
            [OUTLET],
            False,
            "none",
            [("awaiting_approval", "waiting for the manager")],
        ),
        ("the rent portal is down", [], False, "not_a_repair", []),
    ],
)
def test_a_missed_danger_goes_to_a_person(text, problems, details, special, expected):
    message = {"source_id": "m1", "apartment": "3B", "text": text}
    plans = plan_cases(
        message, {"problems": problems, "needs_details": details, "special": special}, CATALOG
    )
    assert [(plan["next_status"], plan["reason"]) for plan in plans] == expected
    assert [plan["case"]["issue_number"] for plan in plans] == list(range(1, len(plans) + 1))
    assert all(plan["case"]["description"] == text for plan in plans)
