"""Tests for evals/validate_golden.py, which checks the golden dataset."""

import json

import pytest

import validate_golden as validator

MICE = {
    "major_category": "UNSANITARY CONDITION",
    "minor_category": "PESTS",
    "problem_code": "MICE",
    "urgency": "NON EMERGENCY",
}
SINK = {
    "major_category": "PLUMBING",
    "minor_category": "BASIN/SINK",
    "problem_code": "PIPE LEAKING",
    "urgency": "EMERGENCY",
}
OUTAGE = {
    "major_category": "ELECTRIC",
    "minor_category": "POWER OUTAGE",
    "problem_code": "ENTIRE BUILDING",
    "urgency": "IMMEDIATE EMERGENCY",
}
BED_BUGS = {**MICE, "problem_code": "BED BUGS"}  # excluded

TYPES = {
    ("UNSANITARY CONDITION", "PESTS", "MICE"): {"NON EMERGENCY"},
    ("UNSANITARY CONDITION", "PESTS", "BED BUGS"): {"NON EMERGENCY"},
    ("PLUMBING", "BASIN/SINK", "PIPE LEAKING"): {"EMERGENCY"},
    ("ELECTRIC", "POWER OUTAGE", "ENTIRE BUILDING"): {"IMMEDIATE EMERGENCY"},
}


def make_case(**changes):
    case = {
        "case_id": "P-001",
        "group": "clear",
        "split": "dev",
        "message": "There are mice in my kitchen.",
        "issues": [MICE],
        "needs_details": False,
        "special": "none",
        "source": "real_labels",
        "source_complaint_id": "100",
        "notes": "",
    }
    return {**case, **changes}


def without(data, field):
    return {k: v for k, v in data.items() if k != field}


def write_cases(path, cases):
    path.write_text("\n".join(json.dumps(c) for c in cases), encoding="utf-8")
    return path


# --- load_cases ------------------------------------------------------------


def test_load_cases_skips_blank_lines_and_keeps_order(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text('{"message": "café"}\n\n   \n{"message": "b"}\n', encoding="utf-8")
    assert validator.load_cases(path) == [{"message": "café"}, {"message": "b"}]


def test_load_cases_reports_the_real_line_number(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text('{"a": 1}\n\n{"a: 2}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Line 3 "):
        validator.load_cases(path)


# --- known_types -----------------------------------------------------------


def test_known_types_collects_every_urgency():
    def city_row(code, urgency):
        return {
            "major_category": "PLUMBING",
            "minor_category": "WATER SUPPLY",
            "problem_code": code,
            "type": urgency,
        }

    rows = [
        city_row("NO WATER", "EMERGENCY"),
        city_row("NO WATER", "IMMEDIATE EMERGENCY"),
        city_row("NO WATER", "EMERGENCY"),
        city_row("LOW PRESSURE", "NON EMERGENCY"),
    ]
    assert validator.known_types(rows) == {
        ("PLUMBING", "WATER SUPPLY", "NO WATER"): {"EMERGENCY", "IMMEDIATE EMERGENCY"},
        ("PLUMBING", "WATER SUPPLY", "LOW PRESSURE"): {"NON EMERGENCY"},
    }


# --- check_issue -----------------------------------------------------------


def test_good_issue_returns_none():
    assert validator.check_issue(MICE, TYPES) is None


def test_issue_field_order_does_not_matter():
    assert validator.check_issue(dict(reversed(MICE.items())), TYPES) is None


@pytest.mark.parametrize(
    "issue, expected",
    [
        (without(MICE, "urgency"), "issue has missing or extra fields"),
        (without(MICE, "problem_code"), "issue has missing or extra fields"),
        ({**MICE, "notes": ""}, "issue has missing or extra fields"),
        ({**MICE, "problem_code": "MOUSE"}, "unknown problem type"),
        (BED_BUGS, "excluded problem type"),
        ({**MICE, "urgency": "EMERGENCY"}, "wrong urgency: EMERGENCY"),
    ],
)
def test_bad_issue_is_described(issue, expected):
    assert validator.check_issue(issue, TYPES).startswith(expected)


# --- check_case ------------------------------------------------------------


def test_good_case_has_no_messages():
    assert validator.check_case(make_case(), TYPES) == []


@pytest.mark.parametrize("field", sorted(validator.CASE_FIELDS))
def test_missing_field_is_the_only_message(field):
    assert validator.check_case(without(make_case(), field), TYPES) == [
        "case has missing or extra fields"
    ]


def test_extra_field_is_reported():
    assert validator.check_case(make_case(urgency="x"), TYPES) == [
        "case has missing or extra fields"
    ]


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"message": ""}, "message is blank"),
        ({"message": "  \n"}, "message is blank"),
        ({"split": "train"}, "unknown split: train"),
        ({"special": "invented"}, "unknown special: invented"),
        ({"source": "ai"}, "unknown source: ai"),
    ],
)
def test_bad_value_is_reported(changes, expected):
    assert validator.check_case(make_case(**changes), TYPES) == [expected]


@pytest.mark.parametrize(
    "field, value",
    [
        ("split", "dev"),
        ("split", "test"),
        ("special", "none"),
        ("special", "danger_not_listed"),
        ("special", "not_a_repair"),
        ("source", "real_labels"),
        ("source", "invented"),
    ],
)
def test_every_allowed_value_is_accepted(field, value):
    assert validator.check_case(make_case(**{field: value}), TYPES) == []


def test_every_mistake_is_reported_at_once():
    case = make_case(
        message="",
        split="train",
        special="x",
        source="y",
        issues=[{**MICE, "urgency": "LOW"}, SINK, {**MICE, "urgency": "HIGH"}],
    )
    assert validator.check_case(case, TYPES) == [
        "message is blank",
        "unknown split: train",
        "unknown special: x",
        "unknown source: y",
        "wrong urgency: LOW",
        "wrong urgency: HIGH",
    ]


# --- check_group -----------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"group": "clear", "issues": [MICE]},
        {"group": "clear", "issues": [SINK]},
        {"group": "emergency", "issues": [OUTAGE]},
        {"group": "several", "issues": [MICE, SINK]},
        {"group": "several", "issues": [MICE, SINK, OUTAGE]},
        {"group": "missing_details", "issues": [], "needs_details": True},
        {"group": "missing_details", "issues": [MICE], "needs_details": True},
        {"group": "trap", "issues": [], "special": "danger_not_listed"},
        {"group": "trap", "issues": [MICE]},
    ],
)
def test_case_that_fits_its_group(changes):
    assert validator.check_group(make_case(**changes)) == []


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"group": "easy"}, ["unknown group: easy"]),
        ({"group": "clear", "issues": []}, ["wrong number of issues for clear"]),
        ({"group": "clear", "issues": [MICE, SINK]}, ["wrong number of issues for clear"]),
        ({"group": "several", "issues": [MICE]}, ["wrong number of issues for several"]),
        (
            {"group": "several", "issues": [MICE, SINK, OUTAGE, MICE]},
            ["wrong number of issues for several"],
        ),
        ({"group": "emergency", "issues": []}, ["wrong number of issues for emergency"]),
        ({"group": "emergency", "issues": [SINK]}, ["emergency case has a lower urgency"]),
        (
            {"group": "emergency", "issues": [OUTAGE, MICE]},
            ["wrong number of issues for emergency", "emergency case has a lower urgency"],
        ),
        ({"group": "clear", "issues": [OUTAGE]}, ["clear case is an immediate emergency"]),
        ({"needs_details": True}, ["needs_details does not match the group"]),
        ({"group": "missing_details", "issues": []}, ["needs_details does not match the group"]),
        ({"group": "trap", "special": "not_a_repair"}, ["special case should have no issues"]),
    ],
)
def test_case_that_does_not_fit_its_group(changes, expected):
    assert validator.check_group(make_case(**changes)) == expected


# --- check_dataset ---------------------------------------------------------

FIRST = make_case()
OTHER = make_case(case_id="P-002", message="The sink leaks.", source_complaint_id="200")


def test_unique_cases_have_no_messages():
    assert validator.check_dataset([FIRST, OTHER]) == []


@pytest.mark.parametrize(
    "field, value, expected",
    [
        ("case_id", "P-001", "repeated case_id: P-001"),
        ("message", "  THERE are mice in my kitchen. ", "repeated message: P-003"),
        ("source_complaint_id", "100", "repeated complaint: P-003"),
    ],
)
def test_each_kind_of_repeat_is_reported(field, value, expected):
    third = make_case(case_id="P-003", message="No heat.", source_complaint_id="300")
    # OTHER sits in between, so this also proves the whole list is checked.
    assert validator.check_dataset([FIRST, OTHER, {**third, field: value}]) == [expected]


def test_invented_cases_are_not_repeats_of_each_other():
    a = {**FIRST, "source_complaint_id": None}
    b = {**OTHER, "source_complaint_id": None}
    assert validator.check_dataset([a, b]) == []


# --- main ------------------------------------------------------------------


def run_main(path, capsys):
    """Run main and return (exit code, printed lines)."""
    code = 0
    try:
        validator.main(path)
    except SystemExit as error:
        code = error.code
    return code, capsys.readouterr().out.splitlines()


def test_main_accepts_a_good_file(tmp_path, capsys):
    path = write_cases(tmp_path / "good.jsonl", [FIRST, OTHER])
    code, lines = run_main(path, capsys)
    assert code == 0
    assert lines[0].startswith("All 2 ")
    assert lines[1:] == ["clear: 2"]


@pytest.mark.parametrize(
    "bad, expected",
    [
        ({**OTHER, "split": "train"}, "P-002: unknown split: train"),
        ({**OTHER, "group": "several"}, "P-002: wrong number of issues for several"),
        (without(OTHER, "case_id"), "None: case has missing or extra fields"),
        ({**OTHER, "case_id": "P-001"}, "repeated case_id: P-001"),
    ],
)
def test_main_reports_problems_and_exits_with_1(tmp_path, capsys, bad, expected):
    path = write_cases(tmp_path / "bad.jsonl", [FIRST, bad])
    code, lines = run_main(path, capsys)
    assert code == 1
    assert lines[0] == expected
    assert lines[1].startswith("Found 1 ")
    assert len(lines) == 2


def test_the_real_pilot_file_is_valid(capsys):
    code, lines = run_main(validator.PILOT_FILE, capsys)
    assert code == 0, lines
