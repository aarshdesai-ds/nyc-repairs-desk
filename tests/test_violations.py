"""Tests for violations.py, which works out the city's repair deadlines."""

from datetime import date

import pytest

from repairs_desk.deadlines import violations

ISSUED = date(2026, 11, 10)


def notice(**changes):
    """A class B notice whose city dates match our rule."""
    violation = {
        "violationid": "1",
        "class": "B",
        "ordernumber": "508",
        "novissueddate": "2026-11-10T00:00:00.000",
        "originalcorrectbydate": "2026-12-15T00:00:00.000",
        "originalcertifybydate": "2026-12-29T00:00:00.000",
    }
    return {**violation, **changes}


# --- load_violations and to_date -------------------------------------------


def test_load_violations_reads_utf8(tmp_path):
    path = tmp_path / "violations.json"
    path.write_text('[{"novdescription": "§ 27-2005"}]', encoding="utf-8")
    assert violations.load_violations(path) == [{"novdescription": "§ 27-2005"}]


def test_to_date_drops_the_time():
    assert violations.to_date("2026-11-10T00:00:00.000") == ISSUED


def test_to_date_refuses_a_bad_date():
    with pytest.raises(ValueError):
        violations.to_date("not a date")


# --- categorize ------------------------------------------------------------


@pytest.mark.parametrize(
    "category, order_numbers",
    [
        ("heat_hot_water", ["664", "666", "670", "674", "970"]),
        ("lead", ["616", "617", "618", "619", "620", "621", "622", "624", "625"]),
        ("self_closing_door", ["530", "536", "693", "698"]),
        ("pests", ["567", "568", "569", "867"]),
        ("mold", ["550"]),
        ("window_guards", ["790", "791"]),
        ("fire_guard", ["1499"]),
        ("other_immediate", ["501", "577", "810", "99999"]),
    ],
)
def test_class_c_uses_the_order_number(category, order_numbers):
    assert {violations.categorize("C", n) for n in order_numbers} == {category}


@pytest.mark.parametrize(
    "violation_class, expected",
    [
        ("A", "non_hazardous"),
        ("B", "hazardous"),
        ("I", "repair_order"),
        ("c", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_other_classes_ignore_the_order_number(violation_class, expected):
    # 550 is mold, but only for class C.
    assert violations.categorize(violation_class, "550") == expected


# --- deadlines -------------------------------------------------------------


@pytest.mark.parametrize(
    "category, correct_by, certify_by",
    [
        ("non_hazardous", date(2027, 2, 13), date(2027, 2, 27)),
        ("hazardous", date(2026, 12, 15), date(2026, 12, 29)),
        ("mold", date(2026, 12, 6), date(2026, 12, 11)),
        ("pests", date(2026, 12, 6), date(2026, 12, 11)),
        ("window_guards", date(2026, 12, 6), date(2026, 12, 11)),
        ("self_closing_door", date(2026, 11, 24), date(2026, 11, 29)),
        ("other_immediate", date(2026, 11, 16), date(2026, 11, 23)),
    ],
)
def test_deadlines_with_a_fixed_rule(category, correct_by, certify_by):
    assert violations.deadlines(category, ISSUED) == {
        "status": "success",
        "correct_by": correct_by,
        "certify_by": certify_by,
    }


def test_deadlines_handle_a_leap_year():
    result = violations.deadlines("other_immediate", date(2028, 2, 24))
    assert result["correct_by"] == date(2028, 3, 1)


@pytest.mark.parametrize("category", ["heat_hot_water", "fire_guard"])
def test_urgent_categories_get_no_date(category):
    assert violations.deadlines(category, ISSUED) == {"status": "act_now"}


@pytest.mark.parametrize("category", ["lead", "repair_order", "unknown", "a new one"])
def test_categories_without_a_rule_go_to_a_person(category):
    assert violations.deadlines(category, ISSUED) == {"status": "manual_review"}


# --- compare_with_city -----------------------------------------------------


def test_compare_counts_each_kind_of_result():
    result = violations.compare_with_city(
        [
            notice(violationid="1"),
            notice(violationid="2", originalcorrectbydate="2026-12-16T00:00:00.000"),
            notice(violationid="3", originalcertifybydate="2026-12-30T00:00:00.000"),
            notice(violationid="4", **{"class": "C", "ordernumber": "670"}),
            notice(violationid="5", **{"class": "C", "ordernumber": "617"}),
            notice(violationid="6"),
            notice(violationid="7"),
        ]
    )
    assert result == {"matched": 3, "mismatched": 2, "skipped": 2, "mismatched_ids": ["2", "3"]}


def test_compare_with_no_violations():
    assert violations.compare_with_city([]) == {
        "matched": 0,
        "mismatched": 0,
        "skipped": 0,
        "mismatched_ids": [],
    }


# --- on the real city data -------------------------------------------------


@pytest.fixture(scope="module")
def city_violations():
    return violations.load_violations(violations.VIOLATIONS_FILE)


def test_at_least_99_percent_match_the_city(city_violations):
    result = violations.compare_with_city(city_violations)
    checked = result["matched"] + result["mismatched"]
    assert checked + result["skipped"] == len(city_violations) == 2000
    assert result["matched"] / checked >= 0.99
    # Guards against passing by skipping the hard ones.
    assert result["skipped"] <= 120


def test_our_date_is_never_later_than_the_citys(city_violations):
    late = []
    for v in city_violations:
        category = violations.categorize(v["class"], v["ordernumber"])
        result = violations.deadlines(category, violations.to_date(v["novissueddate"]))
        if result["status"] == "success" and (
            result["correct_by"] > violations.to_date(v["originalcorrectbydate"])
            or result["certify_by"] > violations.to_date(v["originalcertifybydate"])
        ):
            late.append(v["violationid"])
    assert late == []
