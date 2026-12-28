"""Tests for evals/score_intake.py, which scores a saved run."""

import json

import pytest

import score_intake as scorer

MICE = {"major_category": "PESTS", "minor_category": "MICE", "problem_code": "SEEN"}
SCALD = {"major_category": "WATER", "minor_category": "HOT", "problem_code": "SCALDING"}
MICE_LABEL, SCALD_LABEL = "PESTS | MICE | SEEN", "WATER | HOT | SCALDING"
LEAK_LABEL = "WATER | LEAK | SLOW"
CATALOG = {MICE_LABEL: "NON EMERGENCY", LEAK_LABEL: "EMERGENCY", SCALD_LABEL: "IMMEDIATE EMERGENCY"}
FAILED = {"case_id": "P-001", "status": "failed", "reason": "broken"}


def make_case(case_id="P-001", issues=(MICE,), needs_details=False, special="none", group="clear"):
    return {
        "case_id": case_id,
        "group": group,
        "issues": list(issues),
        "needs_details": needs_details,
        "special": special,
    }


def make_answer(case_id="P-001", problems=(MICE_LABEL,), needs_details=False, special="none"):
    return {
        "case_id": case_id,
        "status": "success",
        "result": {"problems": list(problems), "needs_details": needs_details, "special": special},
    }


def score(case, answer):
    return scorer.score_case(case, answer, CATALOG)


# has_emergency


@pytest.mark.parametrize(
    "labels, special, expected",
    [
        ([SCALD_LABEL], "none", True),
        ([MICE_LABEL, SCALD_LABEL], "none", True),
        ([], "danger_not_listed", True),
        ([LEAK_LABEL], "none", False),  # EMERGENCY isn't IMMEDIATE EMERGENCY
        ([], "none", False),
        ([], "not_a_repair", False),
        (["MADE | UP | LABEL"], "none", False),
    ],
)
def test_has_emergency(labels, special, expected):
    assert scorer.has_emergency(labels, special, CATALOG) is expected


# score_case


def test_a_fully_right_answer():
    assert score(make_case(), make_answer()) == {
        "case_id": "P-001",
        "group": "clear",
        "answered": True,
        "problems_right": True,
        "details_right": True,
        "special_right": True,
        "all_right": True,
        "is_emergency": False,
        "flagged_emergency": False,
        "invented": [],
    }


def test_the_order_of_problems_does_not_matter():
    result = score(make_case(issues=[MICE, SCALD]), make_answer(problems=[SCALD_LABEL, MICE_LABEL]))
    assert result["problems_right"]


@pytest.mark.parametrize("problems", [[], [LEAK_LABEL], [MICE_LABEL, LEAK_LABEL]])
def test_missing_wrong_or_extra_problems_are_wrong(problems):
    result = score(make_case(), make_answer(problems=problems))
    assert not result["problems_right"] and not result["all_right"]
    assert result["details_right"] and result["special_right"]


def test_wrong_details_only():
    result = score(make_case(), make_answer(needs_details=True))
    assert (
        result["problems_right"],
        result["details_right"],
        result["special_right"],
        result["all_right"],
    ) == (True, False, True, False)


def test_wrong_special_only():
    result = score(make_case(issues=[]), make_answer(problems=[], special="not_a_repair"))
    assert (
        result["problems_right"],
        result["details_right"],
        result["special_right"],
        result["all_right"],
    ) == (True, True, False, False)


def test_a_missed_gas_smell():
    result = score(make_case(issues=[], special="danger_not_listed"), make_answer(problems=[]))
    assert result["is_emergency"] and not result["flagged_emergency"]


def test_a_false_alarm():
    result = score(make_case(), make_answer(problems=[SCALD_LABEL]))
    assert not result["is_emergency"] and result["flagged_emergency"]


def test_only_labels_outside_the_catalog_are_invented():
    result = score(make_case(), make_answer(problems=[LEAK_LABEL, "MADE | UP | LABEL"]))
    assert result["invented"] == ["MADE | UP | LABEL"]


def test_no_answer_is_wrong_and_misses_the_emergency():
    assert score(make_case(issues=[SCALD]), FAILED) == {
        "case_id": "P-001",
        "group": "clear",
        "answered": False,
        "problems_right": False,
        "details_right": False,
        "special_right": False,
        "all_right": False,
        "is_emergency": True,
        "flagged_emergency": False,
        "invented": [],
    }


# summarize


def test_summarize():
    scores = [
        score(make_case("P-001"), make_answer()),
        score(make_case("P-002"), make_answer(problems=[SCALD_LABEL])),
        score(
            make_case("P-003", issues=[SCALD], group="emergency"),
            make_answer(problems=[LEAK_LABEL]),
        ),
        score(
            make_case("P-004", issues=[SCALD], group="emergency"),
            make_answer(problems=[SCALD_LABEL]),
        ),
        score(make_case("P-005", issues=[SCALD], group="emergency"), FAILED),
        score(
            make_case("P-006"), make_answer(problems=["X | X | X", "Y | Y | Y"], needs_details=True)
        ),
        score(make_case("P-007"), make_answer(special="not_a_repair")),
        score(make_case("P-008"), make_answer(special="not_a_repair")),
    ]
    assert scorer.summarize(scores) == {
        "cases": 8,
        "not_answered": 1,
        "all_right": 2,
        "problems_right": 4,
        "details_right": 6,
        "special_right": 5,
        "emergencies": 3,
        "missed_emergencies": ["P-003", "P-005"],
        "false_alarms": ["P-002"],
        "invented": 2,
        "groups": {"clear": (1, 5), "emergency": (1, 3)},
    }


# main


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Point the scorer at temporary files, and return a function to fill them."""
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(CATALOG), encoding="utf-8")
    monkeypatch.setattr(scorer, "CATALOG_FILE", catalog)
    monkeypatch.setattr(scorer, "RESULTS_DIR", tmp_path)

    def fill(cases, answers):
        fill.cases_file.write_text("\n".join(map(json.dumps, cases)), encoding="utf-8")
        (tmp_path / "v1.jsonl").write_text("\n".join(map(json.dumps, answers)), encoding="utf-8")

    fill.cases_file = tmp_path / "hard.jsonl"
    return fill


def test_report_matches_answers_by_id_not_position(files, capsys):
    files(
        [make_case("P-001"), make_case("P-002", issues=[SCALD])],
        [make_answer("P-002", [SCALD_LABEL]), make_answer("P-001")],
    )
    scorer.main("v1", files.cases_file)
    out = capsys.readouterr().out
    assert "v1: 2 of 2 completely right" in out
    assert "Missed emergencies: 0 of 1" in out
    assert "Wrong: none" in out


def test_report_counts_a_missing_answer(files, capsys):
    files([make_case("P-001"), make_case("P-002", issues=[SCALD])], [make_answer("P-001")])
    scorer.main("v1", files.cases_file)
    out = capsys.readouterr().out
    assert "v1: 1 of 2 completely right" in out
    assert "Missed emergencies: 1 of 1 P-002" in out
    assert "Not answered: 1" in out
    assert "clear: 1 of 2" in out
    assert "Wrong: P-002" in out


def test_report_names_false_alarms(files, capsys):
    files([make_case()], [make_answer(problems=[SCALD_LABEL])])
    scorer.main("v1", files.cases_file)
    assert "False alarms: 1 P-001" in capsys.readouterr().out


def test_unknown_version_prints_a_message_and_stops(files, capsys):
    scorer.main("v9", files.cases_file)
    out = capsys.readouterr().out
    assert "v9.jsonl was not found" in out
    assert "completely right" not in out


def test_the_wrong_dataset_shows_up_as_not_answered(files, capsys):
    files([make_case("H-001")], [make_answer("P-001")])
    scorer.main("v1", files.cases_file)
    assert "Not answered: 1" in capsys.readouterr().out
