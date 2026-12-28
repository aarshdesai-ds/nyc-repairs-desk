ALLOWED_MOVES = {
    "new": {"needs_details", "needs_review", "awaiting_approval", "approved", "closed"},
    "needs_details": {"new", "closed"},
    "needs_review": {"awaiting_approval", "approved", "closed"},
    "awaiting_approval": {"approved", "closed"},
    "approved": {"scheduled", "closed"},
    "scheduled": {"fixed", "approved"},
    "fixed": {"closed", "approved"},
    "closed": set(),
}


def can_move(current, new):
    """Check whether a case may go from one status to another.

    Args:
        current: The status the case has now.
        new: The status it would move to.

    Returns:
        True if the move is allowed, else False. Unknown statuses and
        moving to the same status both give False.
    """
    allowed_moves = ALLOWED_MOVES.get(current, set())
    return new in allowed_moves
