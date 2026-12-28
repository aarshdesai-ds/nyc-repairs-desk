import json
import sys
from collections import Counter

from sample_complaints import (
    COMPLAINTS_FILE,
    EXCLUDED_TYPES,
    PILOT_FILE,
    load_complaints,
    problem_type,
)

ISSUE_FIELDS = {"major_category", "minor_category", "problem_code", "urgency"}
CASE_FIELDS = {
    "case_id",
    "group",
    "split",
    "message",
    "issues",
    "needs_details",
    "special",
    "source",
    "source_complaint_id",
    "notes",
}
SPLITS = {"dev", "test"}
SPECIALS = {"none", "danger_not_listed", "not_a_repair"}
SOURCES = {"real_labels", "invented"}
GROUP_SIZES = {
    "clear": (1, 1),
    "emergency": (1, 1),
    "several": (2, 3),
    "missing_details": (0, 3),
    "trap": (0, 3),
}


def load_cases(path):
    """Read a golden dataset file, with one JSON case per line.

    Blank lines are skipped.

    Args:
        path: Path to the JSONL file, e.g. evals/pilot.jsonl.

    Returns:
        A list of dicts, one for each case, in file order.

    Raises:
        ValueError: If a line is not valid JSON. The message gives the
            line number.
    """
    rows = []
    with open(path, encoding="utf-8") as f:
        for idx, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"Line {idx} is not valid Json: {e}")
    return rows


def known_types(rows):
    """List the city's real problem types and the urgencies of each.

    Used to catch typos and wrong urgencies in the golden dataset.

    Args:
        rows: The list returned by load_complaints.

    Returns:
        A dict of problem type to the set of urgencies seen for it. Each
        key is a (major_category, minor_category, problem_code) tuple.
        Most types have one urgency, but a few have more.
    """
    types = {}
    for problem in rows:
        if problem_type(problem) not in types:
            types[problem_type(problem)] = set()
        types[problem_type(problem)].add(problem["type"])
    return types


def check_issue(issue, types):
    """Check one issue from a golden case.

    Args:
        issue: One dict from a case's "issues" list.
        types: The dict returned by known_types.

    Returns:
        A message describing the first thing wrong, or None if the
        issue is fine.
    """
    if set(issue.keys()) != ISSUE_FIELDS:
        return "issue has missing or extra fields"
    full_type = problem_type(issue)
    if full_type not in types:
        return f"unknown problem type: {problem_type(issue)}"
    if full_type in EXCLUDED_TYPES:
        return f"excluded problem type: {problem_type(issue)}"
    if issue["urgency"] not in types[full_type]:
        return f"wrong urgency: {issue['urgency']}"
    return None


def check_case(case, types):
    """Check one golden case and every issue inside it.

    Args:
        case: One dict returned by load_cases.
        types: The dict returned by known_types.

    Returns:
        A list of messages, one for each thing wrong. Empty if the case
        is fine. If the field names are wrong, only that is reported,
        because the other checks need every field.
    """
    messages = []
    if set(case.keys()) != CASE_FIELDS:
        messages.append("case has missing or extra fields")
        return messages
    if not case["message"].strip():
        messages.append("message is blank")
    if case["split"] not in SPLITS:
        messages.append(f"unknown split: {case['split']}")
    if case["special"] not in SPECIALS:
        messages.append(f"unknown special: {case['special']}")
    if case["source"] not in SOURCES:
        messages.append(f"unknown source: {case['source']}")
    for issue in case["issues"]:
        message = check_issue(issue, types)
        if message is not None:
            messages.append(message)
    return messages


def check_group(case):
    """Check that a case fits the group it is in.

    Expects a case that has already passed check_case.

    Args:
        case: One dict returned by load_cases.

    Returns:
        A list of messages, one for each thing wrong. Empty if the case
        fits its group.
    """
    messages = []
    group = case["group"]
    if group not in GROUP_SIZES:
        messages.append(f"unknown group: {group}")
        return messages
    min_value, max_value = GROUP_SIZES[group]
    if not min_value <= len(case["issues"]) <= max_value:
        messages.append(f"wrong number of issues for {group}")
    if group == "emergency" and any(
        issue["urgency"] != "IMMEDIATE EMERGENCY" for issue in case["issues"]
    ):
        messages.append("emergency case has a lower urgency")
    if group == "clear" and any(
        issue["urgency"] == "IMMEDIATE EMERGENCY" for issue in case["issues"]
    ):
        messages.append("clear case is an immediate emergency")
    if (group == "missing_details") != case["needs_details"]:
        messages.append("needs_details does not match the group")
    if case["special"] != "none" and len(case["issues"]) > 0:
        messages.append("special case should have no issues")
    return messages


def check_dataset(cases):
    """Check for repeats across the whole dataset.

    Messages are compared without case or surrounding spaces. Invented
    cases have no complaint ID, so that check skips them.

    Args:
        cases: The list returned by load_cases.

    Returns:
        A list of messages, one for each repeat. Empty if every case is
        unique.
    """
    messages = []
    seen_ids, seen_messages, seen_complaints = set(), set(), set()
    for case in cases:
        if case["case_id"] in seen_ids:
            messages.append(f"repeated case_id: {case['case_id']}")
        else:
            seen_ids.add(case["case_id"])

        cleaned_message = case["message"].strip().lower()
        if cleaned_message in seen_messages:
            messages.append(f"repeated message: {case['case_id']}")
        else:
            seen_messages.add(cleaned_message)

        if (
            case["source_complaint_id"] is not None
            and case["source_complaint_id"] in seen_complaints
        ):
            messages.append(f"repeated complaint: {case['case_id']}")
        else:
            seen_complaints.add(case["source_complaint_id"])

    return messages


def main(path):
    """Check a golden dataset and print the result.

    Repeats are only checked once every case is valid on its own. Exits
    with code 1 if anything is wrong, so other programs can tell that
    the check failed.

    Args:
        path: Path to the JSONL file, e.g. evals/pilot.jsonl.
    """
    cases = load_cases(path)
    types = known_types(load_complaints(COMPLAINTS_FILE))
    problems = []
    for case in cases:
        case_problems = check_case(case, types)
        if not case_problems:
            case_problems = check_group(case)
        for problem in case_problems:
            problems.append(f"{case.get('case_id')}: {problem}")

    if not problems:
        dataset_problems = check_dataset(cases)
        for problem in dataset_problems:
            problems.append(problem)

    if problems:
        for problem in problems:
            print(problem, end="\n")
        print(f"Found {len(problems)} problems.")
        sys.exit(1)

    print(f"All {len(cases)} are valid.")

    for group, count in Counter(case["group"] for case in cases).items():
        print(f"{group}: {count}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cases_file = PILOT_FILE.parent / f"{sys.argv[1]}.jsonl"
    else:
        cases_file = PILOT_FILE
    main(cases_file)
