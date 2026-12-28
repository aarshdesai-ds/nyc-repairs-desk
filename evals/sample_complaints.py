import json
import random
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent

COMPLAINTS_FILE = PROJECT_DIR / "data" / "complaints_sample.json"
PILOT_FILE = PROJECT_DIR / "evals" / "pilot.jsonl"
SEED = 7

EXCLUDED_TYPES = {
    ("PLUMBING", "WATER SUPPLY", "NO WATER"),
    ("PLUMBING", "WATER SUPPLY", "NO HOT WATER"),
    ("DOOR/WINDOW", "DOOR", "NOT SELF-CLOSING"),
    ("ELECTRIC", "NO LIGHTING", "ONE ROOM OR AREA"),
    ("UNSANITARY CONDITION", "PESTS", "BED BUGS"),
    ("OUTSIDE BUILDING", "PAVEMENT", "BROKEN OR CRACKED"),
    ("FLOORING/STAIRS", "FLOOR", "TILE BROKEN OR MISSING"),
    ("LINE OF TRAVEL", "LINE OF TRAVEL", "SCD SURVEY RESULTS"),
    ("GENERAL", "TENANT HARASSMENT", "HARASSMENT"),
}


def load_complaints(path):
    """Read the complaints file downloaded from NYC Open Data.

    Each row is one problem, not one complaint. Problems reported
    together share a complaint_id.

    Args:
        path: Path to the JSON file, e.g. data/complaints_sample.json.

    Returns:
        A list of dicts, one for each problem.
    """
    with open(path, encoding="utf-8") as f:
        complaints = json.load(f)
    return complaints


def group_problems(rows):
    """Group problems that were reported in the same complaint.

    Args:
        rows: The list returned by load_complaints.

    Returns:
        A dict of complaint_id to the list of its problems. Every row
        appears exactly once, in its original order.
    """
    problems = {}
    for problem in rows:
        complaint_id = problem["complaint_id"]
        if complaint_id not in problems:
            problems[complaint_id] = []
        problems[complaint_id].append(problem)
    return problems


def problem_type(problem):
    """Get the full type of one problem.

    All three parts are needed, because the same code can appear under
    different categories.

    Args:
        problem: One row from the complaints file.

    Returns:
        A tuple of (major_category, minor_category, problem_code), e.g.
        ("PLUMBING", "TOILET", "NO WATER").
    """
    return (problem["major_category"], problem["minor_category"], problem["problem_code"])


def is_eligible(problems):
    """Check whether a complaint can be used in the golden dataset.

    One excluded problem rules out the whole complaint, so the answer
    always matches what was really reported. A type is excluded only if
    its category, subcategory and code all match, because codes such as
    "NO WATER" also appear under types that are allowed.

    Args:
        problems: All the problems from one complaint.

    Returns:
        True if none of the problems has an excluded type, else False.
    """
    for problem in problems:
        if problem_type(problem) in EXCLUDED_TYPES:
            return False
    return True


def case_group(problems):
    """Decide which golden dataset group a complaint belongs to.

    Expects a complaint that has already passed is_eligible.

    Args:
        problems: All the problems from one complaint.

    Returns:
        "emergency": one problem, and it is an immediate emergency.
        "clear": one problem with any other urgency.
        "several": two or three problems, all of different types.
        None: anything else, such as more than three problems or the
            same type reported twice.
    """
    if len(problems) == 1 and problems[0]["type"] == "IMMEDIATE EMERGENCY":
        return "emergency"
    elif len(problems) == 1:
        return "clear"
    elif len(problems) > 3:
        return None
    elif 2 <= len(problems) <= 3:
        types = set()
        for problem in problems:
            if problem_type(problem) in types:
                return None
            else:
                types.add(problem_type(problem))
    return "several"


def pick_evenly(items, key, count, rng):
    """Pick items as evenly as possible across buckets.

    Takes one item from each bucket before taking a second from any, so
    common problems don't crowd out rare ones. A bucket that runs out is
    skipped. The original items list is not changed.

    Args:
        items: The items to choose from.
        key: A function that takes one item and returns its bucket name.
        count: How many items to pick.
        rng: A random.Random made with a fixed seed. The same seed and
            the same items always give the same picks.

    Returns:
        A list of exactly count items.

    Raises:
        ValueError: If count is larger than the number of items.
    """
    if count > len(items):
        raise ValueError(f"Cannot pick {count} items: only {len(items)} are available.")
    buckets = {}
    for item in items:
        bucket_name = key(item)
        if bucket_name not in buckets:
            buckets[bucket_name] = []
        buckets[bucket_name].append(item)
    bucket_names = list(buckets.keys())
    rng.shuffle(bucket_names)
    for lst in buckets.values():
        rng.shuffle(lst)

    picked = []
    while len(picked) < count:
        for name in bucket_names:
            values = buckets[name]
            if not values:
                continue
            picked.append(values.pop())
            if len(picked) == count:
                return picked
    return picked


def build_case(case_id, group, problems):
    """Turn one complaint into a golden case with a blank message.

    The right answers come from the city's labels. The message is left
    empty, to be written by hand later.

    Args:
        case_id: The ID for this case, e.g. "P-001".
        group: "clear", "emergency" or "several".
        problems: All the problems from one complaint.

    Returns:
        A dict holding the blank message, the expected answers and
        details of where the case came from. "issues" has one dict per
        problem, with the city's "type" field renamed to "urgency".
    """
    issues = []
    for problem in problems:
        issues.append(
            {
                "major_category": problem["major_category"],
                "minor_category": problem["minor_category"],
                "problem_code": problem["problem_code"],
                "urgency": problem["type"],
            }
        )

    return {
        "case_id": case_id,
        "group": group,
        "split": "dev",
        "message": "",
        "issues": issues,
        "needs_details": False,
        "special": "none",
        "source": "real_labels",
        "source_complaint_id": problems[0]["complaint_id"],
        "notes": "",
    }


def main():
    """Pick the pilot cases and save them to PILOT_FILE.

    Saves 23 cases, one JSON object per line: 10 clear, 8 emergency and
    5 several. The same complaints file and SEED always give the same
    cases.

    Does nothing if PILOT_FILE already exists, so messages that have
    been written are never overwritten.
    """
    if PILOT_FILE.exists():
        print(
            "pilot.jsonl already exists, so nothing was changed. Delete or rename it to create a new one."
        )
        return
    grouped_complaints = group_problems(load_complaints(COMPLAINTS_FILE))

    clear, emergency, several = [], [], []
    for complaint_id in sorted(grouped_complaints.keys()):
        complaint_problems = grouped_complaints[complaint_id]
        if not is_eligible(complaint_problems):
            continue
        group = case_group(complaint_problems)
        if group == "clear":
            clear.append(complaint_problems)
        elif group == "emergency":
            emergency.append(complaint_problems)
        elif group == "several":
            several.append(complaint_problems)

    rng = random.Random(SEED)
    clear_picks = pick_evenly(items=clear, key=lambda x: x[0]["major_category"], count=10, rng=rng)
    emergency_picks = pick_evenly(
        items=emergency, key=lambda x: problem_type(x[0]), count=8, rng=rng
    )
    several_picks = pick_evenly(
        items=several, key=lambda x: x[0]["major_category"], count=5, rng=rng
    )

    cases = []
    groups = [("clear", clear_picks), ("emergency", emergency_picks), ("several", several_picks)]
    for group, picks in groups:
        for problems in picks:
            case_id = f"P-{len(cases) + 1:03d}"
            cases.append(build_case(case_id, group, problems))

    with open(PILOT_FILE, "w", encoding="utf-8") as f:
        for case in cases:
            f.write(json.dumps(case, ensure_ascii=False) + "\n")

    print(f"Saved {len(cases)} cases to {PILOT_FILE.name}.")


if __name__ == "__main__":
    main()
