"""Tests for evals/sample_complaints.py, which picks the pilot cases."""

import json
import random
from collections import Counter

import pytest

import sample_complaints as sampler

MICE = ("UNSANITARY CONDITION", "PESTS", "MICE")
SINK = ("PLUMBING", "BASIN/SINK", "PIPE LEAKING")
TOILET = ("PLUMBING", "TOILET", "NO WATER")
WALL = ("PAINT/PLASTER", "WALL", "CHIPPED/PEELING/FLAKING")
NO_WATER = ("PLUMBING", "WATER SUPPLY", "NO WATER")  # excluded


def row(full_type=MICE, urgency="NON EMERGENCY", complaint_id="1"):
    major, minor, code = full_type
    return {
        "complaint_id": complaint_id,
        "problem_id": "9",
        "type": urgency,
        "major_category": major,
        "minor_category": minor,
        "problem_code": code,
    }


# --- load_complaints and group_problems ------------------------------------


def test_load_complaints_reads_utf8_rows(tmp_path):
    path = tmp_path / "rows.json"
    path.write_text('[{"space_type": "Café"}]', encoding="utf-8")
    assert sampler.load_complaints(path) == [{"space_type": "Café"}]


def test_group_problems_keeps_every_row_in_order():
    a1, b1, a2 = row(complaint_id="a"), row(complaint_id="b"), row(SINK, complaint_id="a")
    assert sampler.group_problems([a1, b1, a2]) == {"a": [a1, a2], "b": [b1]}


def test_group_problems_with_no_rows():
    assert sampler.group_problems([]) == {}


# --- problem_type and is_eligible ------------------------------------------


def test_problem_type_uses_all_three_parts_in_order():
    assert sampler.problem_type(row(TOILET)) == TOILET


def test_excluded_type_is_not_eligible():
    assert sampler.is_eligible([row(NO_WATER)]) is False


def test_same_code_under_another_category_is_eligible():
    assert sampler.is_eligible([row(TOILET)]) is True


@pytest.mark.parametrize("types", [[NO_WATER, MICE], [MICE, NO_WATER]])
def test_one_excluded_problem_rules_out_the_complaint(types):
    assert sampler.is_eligible([row(t) for t in types]) is False


# --- case_group ------------------------------------------------------------


@pytest.mark.parametrize(
    "problems, expected",
    [
        ([row(urgency="IMMEDIATE EMERGENCY")], "emergency"),
        ([row(urgency="EMERGENCY")], "clear"),
        ([row(urgency="NON EMERGENCY")], "clear"),
        ([row(MICE), row(SINK)], "several"),
        ([row(MICE), row(SINK), row(WALL)], "several"),
        ([row(MICE), row(SINK, "IMMEDIATE EMERGENCY")], "several"),
        ([row(MICE), row(SINK), row(WALL), row(TOILET)], None),
        ([row(MICE), row(MICE)], None),
        ([row(MICE), row(SINK), row(MICE)], None),
    ],
)
def test_case_group(problems, expected):
    assert sampler.case_group(problems) == expected


# --- pick_evenly -----------------------------------------------------------

ITEMS = [f"a{n}" for n in range(20)] + ["b0", "b1", "c0"]


def first_letter(item):
    return item[0]


def pick(count, seed=7, items=ITEMS):
    return sampler.pick_evenly(items, first_letter, count, random.Random(seed))


def test_pick_evenly_takes_one_from_each_bucket_first():
    assert Counter(map(first_letter, pick(3))) == {"a": 1, "b": 1, "c": 1}


def test_pick_evenly_skips_buckets_that_run_out():
    assert Counter(map(first_letter, pick(8))) == {"a": 5, "b": 2, "c": 1}


@pytest.mark.parametrize("count", [0, 1, 2, 5, len(ITEMS)])
def test_pick_evenly_returns_exactly_count_different_items(count):
    picked = pick(count)
    assert len(picked) == len(set(picked)) == count


def test_pick_evenly_refuses_more_than_there_are():
    with pytest.raises(ValueError):
        pick(len(ITEMS) + 1)


def test_pick_evenly_same_seed_gives_same_picks():
    assert pick(8) == pick(8)


def test_pick_evenly_shuffles_inside_buckets():
    items = [f"a{n}" for n in range(20)]
    assert len({pick(1, seed, items)[0] for seed in range(20)}) > 1


def test_pick_evenly_shuffles_the_bucket_order():
    assert len({pick(1, seed)[0][0] for seed in range(20)}) > 1


def test_pick_evenly_does_not_change_the_items():
    items = list(ITEMS)
    pick(8, items=items)
    assert items == ITEMS


# --- build_case ------------------------------------------------------------


def test_build_case_has_the_exact_shape():
    problems = [row(MICE, complaint_id="55"), row(SINK, "EMERGENCY", "55")]
    assert sampler.build_case("P-019", "several", problems) == {
        "case_id": "P-019",
        "group": "several",
        "split": "dev",
        "message": "",
        "issues": [
            {
                "major_category": MICE[0],
                "minor_category": MICE[1],
                "problem_code": MICE[2],
                "urgency": "NON EMERGENCY",
            },
            {
                "major_category": SINK[0],
                "minor_category": SINK[1],
                "problem_code": SINK[2],
                "urgency": "EMERGENCY",
            },
        ],
        "needs_details": False,
        "special": "none",
        "source": "real_labels",
        "source_complaint_id": "55",
        "notes": "",
    }


# --- main, on the real complaints file -------------------------------------


def read_cases(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_main_saves_23_numbered_cases(pilot_file):
    sampler.main()
    cases = read_cases(pilot_file)
    assert [c["case_id"] for c in cases] == [f"P-{n:03d}" for n in range(1, 24)]
    assert [c["group"] for c in cases] == ["clear"] * 10 + ["emergency"] * 8 + ["several"] * 5


def test_main_picks_varied_and_allowed_problems(pilot_file):
    sampler.main()
    cases = read_cases(pilot_file)
    issues = [i for c in cases for i in c["issues"]]
    assert not {sampler.problem_type(i) for i in issues} & sampler.EXCLUDED_TYPES
    emergencies = [sampler.problem_type(c["issues"][0]) for c in cases if c["group"] == "emergency"]
    assert len(set(emergencies)) == 8


def test_main_gives_the_same_file_every_time(pilot_file):
    sampler.main()
    first = pilot_file.read_bytes()
    pilot_file.unlink()
    sampler.main()
    assert pilot_file.read_bytes() == first


def test_main_never_overwrites_an_existing_file(pilot_file, capsys):
    pilot_file.write_text("my messages", encoding="utf-8")
    sampler.main()
    assert pilot_file.read_text(encoding="utf-8") == "my messages"
    assert "already exists" in capsys.readouterr().out
