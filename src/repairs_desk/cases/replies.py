SAFETY_TEXT = (
    "This could be dangerous. Leave the apartment now and take everyone with you. "
    "Do not touch light switches or anything electrical. "
    "Call 911 once you are outside."
)
NO_CASE_TEXT = (
    "Thanks for your message. It doesn't look like a repair, so we haven't opened a case."
)
STATUS_TEXT = {
    "approved": "It has been approved. We will arrange the repair.",
    "awaiting_approval": "The manager will review it.",
    "needs_review": "A person will read your message. If anyone is in danger, call 911 now.",
    "needs_details": "Please tell us more: what is wrong, and where is it?",
    "fixed": "The repair has been done.",
    "closed": "This case is closed.",
}
OTHER_STATUS_TEXT = "We are already working on it."


def build_reply(cases):
    """Write the reply to a tenant's message.

    All the wording is fixed. Safety advice always comes first.

    Args:
        cases: The list returned by handle_message.

    Returns:
        The reply as text.
    """
    lines = []
    if not cases:
        return NO_CASE_TEXT
    if any(case["urgency"] == "IMMEDIATE EMERGENCY" and not case["problem_code"] for case in cases):
        lines.append(SAFETY_TEXT)
    for case in cases:
        status_text = STATUS_TEXT.get(case["status"], OTHER_STATUS_TEXT)
        lines.append(f"Case {case['case_id']}: {status_text}")
    return "\n".join(lines)
