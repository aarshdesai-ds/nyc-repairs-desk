from repairs_desk.storage.database import change_status, get_case

WAITING = {"awaiting_approval", "needs_review"}
DECLINED = "declined by manager "


def approve_case(connection, case_id, user_id):
    """Approve a case that is waiting for the manager.

    This does not check who the user is. The caller must make sure they
    are a manager.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.
        user_id: The ID of the manager who approved it.

    Returns:
        A dict with a "status": "success", with "old_status" and
        "new_status"; "not_found"; "not_allowed", with the
        "current_status"; or "conflict" if something else changed the
        case first.
    """
    case = get_case(connection, case_id)
    if case is None:
        return {"status": "not_found"}
    if case["status"] not in WAITING:
        return {"status": "not_allowed", "current_status": case["status"]}
    return change_status(connection, case_id, "approved", f"approved by manager {user_id}")


def decline_case(connection, case_id, user_id, reason):
    """Close a waiting case without repairing it, and record why.

    This does not check who the user is. The caller must make sure they
    are a manager.

    Args:
        connection: An open connection from connect.
        case_id: The ID of the case.
        user_id: The ID of the manager who declined it.
        reason: Why it is declined, in the manager's words.

    Returns:
        A dict with a "status": "success", with "old_status" and
        "new_status"; "invalid", with a "reason", if no reason was
        given or the case came from the city; "not_found";
        "not_allowed", with the "current_status"; or "conflict" if
        something else changed the case first.
    """
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        return {"status": "invalid", "reason": "Please say why this case is declined."}
    case = get_case(connection, case_id)
    if case is None:
        return {"status": "not_found"}
    if case["status"] not in WAITING:
        return {"status": "not_allowed", "current_status": case["status"]}
    if case["source"] == "city":
        return {
            "status": "invalid",
            "reason": "The city requires this repair, so it can't be declined.",
        }
    return change_status(connection, case_id, "closed", f"{DECLINED}{user_id}: {cleaned_reason}")


def decline_reason(history):
    """Find why the manager declined a case.

    Args:
        history: The list from get_history, oldest first.

    Returns:
        The manager's explanation, or "" if the case wasn't declined.
    """
    if not history:
        return ""
    last_reason = history[-1]["reason"]
    if not last_reason.startswith(DECLINED):
        return ""
    return last_reason.split(": ", 1)[1]
