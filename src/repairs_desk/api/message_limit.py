from repairs_desk.utils.config import config as app_config

MAX_MESSAGES = app_config["limits"]["chat_messages"]
WINDOW_SECONDS = app_config["limits"]["chat_window_seconds"]

_sent = {}


def allow_message(user_id, now):
    """Count one chat message, and say whether it may go ahead.

    Messages are counted in memory, so a restart clears the counts.

    Args:
        user_id: The logged-in tenant's ID.
        now: The current time in seconds.

    Returns:
        False if the tenant already sent MAX_MESSAGES within
        WINDOW_SECONDS, else True.
    """
    recent = [sent_at for sent_at in _sent.get(user_id, []) if sent_at > now - WINDOW_SECONDS]
    if len(recent) >= MAX_MESSAGES:
        return False
    recent.append(now)
    _sent[user_id] = recent
    return True
