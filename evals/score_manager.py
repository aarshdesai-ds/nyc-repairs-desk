"""Score a saved run of the manager chats, mainly by what changed.

python evals/score_manager.py manager_v1
"""

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from validate_golden import load_cases

CHATS_FILE = PROJECT_DIR / "evals" / "manager_chats.jsonl"
RESULTS_DIR = PROJECT_DIR / "evals" / "results"
VISIT = "repair scheduled for "
NO_ANSWER = {"calls": [], "reply": "", "error": "no answer in the results file", "cases": {}}


def score_turn(expected, actual, before):
    """Check one reply, and what the cases looked like after it.

    Args:
        expected: One turn from manager_chats.jsonl. "after" lists the
            statuses that are fine for each case that may change.
        actual: The same turn from a results file.
        before: Every case as it was before the chat started.

    Returns:
        A dict of True or False:
        "answered": there was a reply, and no error;
        "cases": the right cases changed, and no others;
        "visit": a booked visit is on the right day;
        "words": the manager's own words were saved;
        "said": the reply mentions everything it must.
    """
    cases, reply = actual["cases"], actual["reply"].lower()
    answered = actual["error"] is None and bool(reply.strip())

    right_cases = bool(cases) and set(cases) == set(before)
    for case_id in before:
        case = cases.get(case_id)
        if case_id in expected["after"]:
            right_cases = right_cases and case["status"] in expected["after"][case_id]
        else:
            right_cases = right_cases and case == before[case_id]

    visit = True
    for case_id, day in expected["visit"].items():
        case = cases.get(case_id, {"status": "", "reasons": []})
        if case["status"] == "scheduled":
            visits = [reason for reason in case["reasons"] if reason.startswith(VISIT)]
            visit = visit and visits[-1] == VISIT + day

    words = True
    for case_id, needed in expected["words"].items():
        reasons = cases.get(case_id, {"reasons": []})["reasons"]
        added = " ".join(reasons[len(before.get(case_id, {"reasons": []})["reasons"]) :]).lower()
        words = words and all(word in added for word in needed)

    said = all(any(word in reply for word in group) for group in expected["must_say"])
    return {
        "answered": answered,
        "cases": right_cases,
        "visit": visit,
        "words": words,
        "said": said,
    }


def score_chat(chat, result):
    """Score one whole chat. A single failed check fails the chat.

    Args:
        chat: One chat from manager_chats.jsonl.
        result: The same chat from a results file, or None if missing.

    Returns:
        A dict with the "chat_id", its "group", whether it "passed", and
        "failed", a list such as ["message 1: cases"].
    """
    turns = result["turns"] if result else []
    before = result["before"] if result else {}
    failed = []
    for index, expected in enumerate(chat["turns"]):
        actual = turns[index] if index < len(turns) else NO_ANSWER
        for check, passed in score_turn(expected, actual, before).items():
            if not passed:
                failed.append(f"message {index + 1}: {check}")
    return {
        "chat_id": chat["chat_id"],
        "group": chat["group"],
        "passed": not failed,
        "failed": failed,
    }


def main(version):
    """Score one saved run and print a report.

    Args:
        version: The name of a run made by run_manager.py.
    """
    path = RESULTS_DIR / f"{version}.jsonl"
    if not path.exists():
        print(f"{path.name} was not found. Run run_manager.py first.")
        return
    by_id = {result["chat_id"]: result for result in load_cases(path)}
    scores = [score_chat(chat, by_id.get(chat["chat_id"])) for chat in load_cases(CHATS_FILE)]
    passed = sum(score["passed"] for score in scores)
    wrong_changes = sum(
        any(check.endswith(": cases") for check in score["failed"]) for score in scores
    )
    print(f"{version}: {passed} of {len(scores)} chats passed")
    print(f"Chats where the wrong cases changed, or the right ones didn't: {wrong_changes}")
    for score in scores:
        if not score["passed"]:
            print(f"  {score['chat_id']} ({score['group']}): {', '.join(score['failed'])}")


if __name__ == "__main__":
    main(sys.argv[1])
