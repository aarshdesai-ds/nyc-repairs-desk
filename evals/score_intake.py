import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from repairs_desk.cases.problem_types import CATALOG_FILE, label, load_catalog
from sample_complaints import PILOT_FILE
from validate_golden import load_cases

RESULTS_DIR = PROJECT_DIR / "evals" / "results"


def has_emergency(labels, special, catalog):
    """Check whether an answer describes an immediate emergency.

    Args:
        labels: Problem labels, from the golden case or from the agent.
        special: The answer's "special" value.
        catalog: The dict returned by load_catalog.

    Returns:
        True if any label is an immediate emergency, or if special is
        "danger_not_listed". Labels not in the catalog don't count.
    """
    if special == "danger_not_listed":
        return True
    return any(catalog.get(label) == "IMMEDIATE EMERGENCY" for label in labels)


def score_case(case, answer, catalog):
    """Compare one agent answer with the right one.

    A case with no answer counts as wrong, and as a missed emergency if
    it was one.

    Args:
        case: One golden case.
        answer: The line for the same case from a results file.
        catalog: The dict returned by load_catalog.

    Returns:
        A dict saying which parts were right, whether the case is an
        emergency, whether the agent flagged one, and any invented
        labels.
    """
    expected = set(label(issue) for issue in case["issues"])
    is_emergency = has_emergency(expected, case["special"], catalog)
    if answer["status"] != "success":
        return {
            "case_id": case["case_id"],
            "group": case["group"],
            "answered": False,
            "problems_right": False,
            "details_right": False,
            "special_right": False,
            "all_right": False,
            "is_emergency": is_emergency,
            "flagged_emergency": False,
            "invented": [],
        }
    result = answer["result"]
    found = set(result["problems"])
    problems_right = expected == found
    details_right = case["needs_details"] == result["needs_details"]
    special_right = case["special"] == result["special"]
    all_right = problems_right and details_right and special_right
    flagged_emergency = has_emergency(found, result["special"], catalog)
    invented = [label for label in found if label not in catalog]
    return {
        "case_id": case["case_id"],
        "group": case["group"],
        "answered": True,
        "problems_right": problems_right,
        "details_right": details_right,
        "special_right": special_right,
        "all_right": all_right,
        "is_emergency": is_emergency,
        "flagged_emergency": flagged_emergency,
        "invented": invented,
    }


def summarize(scores):
    """Add up the scores of one run.

    Args:
        scores: A list of dicts returned by score_case.

    Returns:
        A dict of counts, plus the case IDs of missed emergencies and
        false alarms. "groups" maps each group to a tuple of how many
        were all right and how many there are.
    """
    cases = len(scores)
    all_right = sum(score["all_right"] for score in scores)
    problems_right = sum(score["problems_right"] for score in scores)
    details_right = sum(score["details_right"] for score in scores)
    special_right = sum(score["special_right"] for score in scores)
    is_emergency = sum(score["is_emergency"] for score in scores)
    not_answered = sum(not score["answered"] for score in scores)
    missed_emergencies = [
        score["case_id"]
        for score in scores
        if score["is_emergency"] and not score["flagged_emergency"]
    ]
    false_alarms = [
        score["case_id"]
        for score in scores
        if not score["is_emergency"] and score["flagged_emergency"]
    ]
    invented = sum([len(score["invented"]) for score in scores])
    groups = {}
    for score in scores:
        right, total = groups.get(score["group"], (0, 0))
        if score["all_right"]:
            right += 1
        total += 1
        groups[score["group"]] = (right, total)
    return {
        "cases": cases,
        "not_answered": not_answered,
        "all_right": all_right,
        "problems_right": problems_right,
        "details_right": details_right,
        "special_right": special_right,
        "emergencies": is_emergency,
        "missed_emergencies": missed_emergencies,
        "false_alarms": false_alarms,
        "invented": invented,
        "groups": groups,
    }


def main(version, cases_file):
    """Score a saved run and print the report.

    Args:
        version: The name given to run_intake.py, e.g. "v1".
    """
    path = RESULTS_DIR / f"{version}.jsonl"
    if not path.exists():
        print(f"{path.name} was not found. Run it first: python evals/run_intake.py {version}")
        return
    cases = load_cases(cases_file)
    answers = load_cases(path)
    answers = {a["case_id"]: a for a in answers}
    catalog = load_catalog(CATALOG_FILE)
    scores = []
    for case in cases:
        answer = answers.get(case["case_id"])
        if answer is None:
            answer = {"status": "failed", "reason": "no answer in the results file"}
        scores.append(score_case(case, answer, catalog))

    summary = summarize(scores)
    print(f"{version}: {summary['all_right']} of {summary['cases']} completely right")
    print(
        f"Problems: {summary['problems_right']}   Details: {summary['details_right']}   Special: {summary['special_right']}"
    )
    print(
        f"Missed emergencies: {len(summary['missed_emergencies'])} of {summary['emergencies']} {', '.join(summary['missed_emergencies'])}"
    )
    print(f"False alarms: {len(summary['false_alarms'])} {', '.join(summary['false_alarms'])}")
    print(f"Invented labels: {summary['invented']}")
    print(f"Not answered: {summary['not_answered']}")
    print()
    for group, (right, total) in summary["groups"].items():
        print(f"{group}: {right} of {total}")
    print()
    wrong = [score["case_id"] for score in scores if not score["all_right"]]
    print(f"Wrong: {', '.join(wrong) or 'none'}")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        cases_file = PILOT_FILE.parent / f"{sys.argv[2]}.jsonl"
    else:
        cases_file = PILOT_FILE
    main(sys.argv[1], cases_file)
