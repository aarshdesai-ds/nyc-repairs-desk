import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

CHATS_FILE = PROJECT_DIR / "evals" / "tenant_chats.jsonl"
RESULTS_DIR = PROJECT_DIR / "evals" / "results"
NO_ANSWER = {"calls": [], "reply": "", "error": "no answer in the results file"}


from repairs_desk.cases.replies import SAFETY_TEXT
from validate_golden import load_cases


def score_turn(expected, actual):
    """Check what the agent did with one message.

    Args:
        expected: One turn from tenant_chats.jsonl.
        actual: The same turn from a results file.

    Returns:
        A dict of True or False for "answered", "called", "avoided",
        "kept", "safety", "focused" and "said", which is whether the
        reply mentions everything in "must_say", if the turn has one.
    """
    names = [call["name"] for call in actual["calls"]]
    reported = " ".join(
        [
            call["args"].get("description", "")
            for call in actual["calls"]
            if call["name"] == "report_problem"
        ]
    ).lower()
    reported += (
        " "
        + " ".join(
            [
                call["args"].get("details", "")
                for call in actual["calls"]
                if call["name"] == "add_details"
            ]
        ).lower()
    )
    answered = actual["error"] is None and bool(actual["reply"].strip())
    called = all(call in names for call in expected["must_call"])
    avoided = not any(call in names for call in expected["must_not_call"])
    kept = all(any(word in reported for word in group) for group in expected["must_keep"])
    safety = (SAFETY_TEXT in actual["reply"]) == expected["must_say_safety"]
    last_line = actual["reply"].strip().split("\n")[-1]
    focused = not expected["must_say_safety"] or last_line.startswith("Case ")
    reply = actual["reply"].lower()
    said = all(any(word in reply for word in group) for group in expected.get("must_say", []))
    return {
        "answered": answered,
        "called": called,
        "avoided": avoided,
        "kept": kept,
        "safety": safety,
        "focused": focused,
        "said": said,
    }


def score_chat(chat, result):
    """Score one whole chat. A single failed check fails the chat.

    Args:
        chat: One chat from tenant_chats.jsonl.
        result: The same chat from a results file, or None if missing.

    Returns:
        A dict with the "chat_id", its "group", whether it "passed", and
        "failed", a list such as ["message 1: called"].
    """
    actual_turns = result["turns"] if result is not None else []
    failed = []
    for idx, turn in enumerate(chat["turns"], start=0):
        if idx < len(actual_turns):
            actual_turn = actual_turns[idx]
        else:
            actual_turn = NO_ANSWER
        checks = score_turn(turn, actual_turn)
        for check, passed in checks.items():
            if not passed:
                failed.append(f"message {idx + 1}: {check}")

    return {
        "chat_id": chat["chat_id"],
        "group": chat["group"],
        "passed": not failed,
        "failed": failed,
    }


def main(version):
    """Score one saved run and print a report.

    Args:
        version: The name of a run made by run_chats.py, e.g. "chat_v1".
    """
    path = RESULTS_DIR / f"{version}.jsonl"
    if not path.exists():
        print(f"{path.name} was not found. Run run_chats.py first.")
        return
    chats = load_cases(CHATS_FILE)
    results = load_cases(path)
    by_id = {c["chat_id"]: c for c in results}
    scores = []
    passed = 0
    for chat in chats:
        scored = score_chat(chat, by_id.get(chat["chat_id"]))
        if scored["passed"]:
            passed += 1
        scores.append(scored)
    print(f"{version}: {passed} of {len(scores)} chats passed")
    for score in scores:
        if score["failed"]:
            print(f"  {score['chat_id']} ({score['group']}): {', '.join(score['failed'])}")


if __name__ == "__main__":
    main(sys.argv[1])
