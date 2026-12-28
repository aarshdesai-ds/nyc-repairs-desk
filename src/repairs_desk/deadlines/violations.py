import json
from datetime import date, timedelta
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[3]
VIOLATIONS_FILE = PROJECT_DIR / "data" / "violations_sample.json"
ORDER_CATEGORIES = {
    "664": "heat_hot_water",
    "666": "heat_hot_water",
    "670": "heat_hot_water",
    "674": "heat_hot_water",
    "970": "heat_hot_water",
    "616": "lead",
    "617": "lead",
    "618": "lead",
    "619": "lead",
    "620": "lead",
    "621": "lead",
    "622": "lead",
    "624": "lead",
    "625": "lead",
    "530": "self_closing_door",
    "536": "self_closing_door",
    "693": "self_closing_door",
    "698": "self_closing_door",
    "567": "pests",
    "568": "pests",
    "569": "pests",
    "867": "pests",
    "550": "mold",
    "790": "window_guards",
    "791": "window_guards",
    "1499": "fire_guard",
}
DEADLINE_DAYS = {
    "non_hazardous": (95, 14),
    "hazardous": (35, 14),
    "mold": (26, 5),
    "pests": (26, 5),
    "window_guards": (26, 5),
    "self_closing_door": (14, 5),
    "other_immediate": (6, 7),
}
ACT_NOW = {"heat_hot_water", "fire_guard"}


def load_violations(path):
    """Read the violations file downloaded from NYC Open Data.

    Args:
        path: Path to the JSON file, e.g. data/violations_sample.json.

    Returns:
        A list of dicts, one for each violation.
    """
    with open(path, encoding="utf-8") as f:
        violations = json.load(f)
    return violations


def categorize(violation_class, order_number):
    """Decide which deadline rule applies to a violation.

    Args:
        violation_class: The city's class: "A", "B", "C" or "I".
        order_number: The city's code for the broken rule, as text.
            Only used for class C.

    Returns:
        The category name, e.g. "hazardous" or "pests". A class C order
        number that isn't listed gives "other_immediate", and a class
        that isn't recognised gives "unknown".
    """
    if violation_class == "A":
        return "non_hazardous"
    elif violation_class == "B":
        return "hazardous"
    elif violation_class == "I":
        return "repair_order"
    elif violation_class == "C":
        return ORDER_CATEGORIES.get(order_number, "other_immediate")
    else:
        return "unknown"


def deadlines(category, issued_on):
    """Work out when a violation must be fixed and certified.

    Counts every calendar day. The certify date is counted from the
    correct-by date, not from the issue date.

    Args:
        category: The category returned by categorize.
        issued_on: The date the notice was issued, as a date.

    Returns:
        A dict with a "status":
        "success", with "correct_by" and "certify_by" as dates;
        "act_now" if the repair can't wait; or
        "manual_review" if there is no fixed rule for the category.
    """
    if category in ACT_NOW:
        return {"status": "act_now"}
    elif category not in DEADLINE_DAYS:
        return {"status": "manual_review"}
    else:
        days_to_fix, extra_days = DEADLINE_DAYS.get(category)
        correct_by = issued_on + timedelta(days=days_to_fix)
        certify_by = correct_by + timedelta(days=extra_days)
        return {"status": "success", "correct_by": correct_by, "certify_by": certify_by}


def to_date(text):
    """Turn one of the city's timestamps into a date.

    Args:
        text: A timestamp such as "2026-11-10T00:00:00.000".

    Returns:
        The date part, as a date.
    """
    return date.fromisoformat(text[:10])


def compare_with_city(violations):
    """Compare our deadlines with the ones the city set.

    A violation matches only if both dates are the same. Violations with
    no fixed rule are skipped, not counted as wrong.

    Args:
        violations: The list returned by load_violations.

    Returns:
        A dict with "matched", "mismatched" and "skipped" counts, and
        "mismatched_ids", the violationid of each mismatch.
    """
    matched, mismatched, skipped = 0, 0, 0
    mismatched_ids = []
    for violation in violations:
        violation_class = violation["class"]
        order_number = violation["ordernumber"]
        category = categorize(violation_class, order_number)
        result = deadlines(category=category, issued_on=to_date(violation["novissueddate"]))
        if result["status"] != "success":
            skipped += 1
            continue
        original_correct_by_date = to_date(violation["originalcorrectbydate"])
        original_certify_by_date = to_date(violation["originalcertifybydate"])

        if (result["correct_by"] == original_correct_by_date) and (
            result["certify_by"] == original_certify_by_date
        ):
            matched += 1
        else:
            mismatched += 1
            mismatched_ids.append(violation["violationid"])

    return {
        "matched": matched,
        "mismatched": mismatched,
        "skipped": skipped,
        "mismatched_ids": mismatched_ids,
    }
