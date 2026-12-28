from datetime import date
from textwrap import shorten

from repairs_desk.storage.database import add_reminder, due_cases
from repairs_desk.utils.config import config as app_config

KIND_TEXT = {"overdue": "OVERDUE", "due_today": "due today", "due_soon": "due soon"}
REMIND_DAYS = app_config["deadlines"]["remind_days"]


def reminder_kind(next_deadline: str, today: date):
    """Decide whether a deadline needs a reminder today.

    Args:
        next_deadline: The deadline, as YYYY-MM-DD.
        today: Today's date in New York.

    Returns:
        "overdue", "due_today", "due_soon" if it is at most REMIND_DAYS
        away, or None if no reminder is needed yet.
    """
    next_deadline = date.fromisoformat(next_deadline)
    days_left = (next_deadline - today).days
    if days_left < 0:
        return "overdue"
    elif days_left == 0:
        return "due_today"
    elif days_left <= REMIND_DAYS:
        return "due_soon"
    return None


def check_deadlines(connection, today):
    """Save a reminder for every deadline that needs one today.

    Safe to repeat: a reminder that was already saved is skipped.

    Args:
        connection: An open connection from connect, with its tables.
        today: Today's date in New York.

    Returns:
        A list of the new reminders, the most urgent first. Each has the
        "case_id", "apartment", "description", "kind" and "deadline".
    """
    new_reminders = []
    for case in due_cases(connection, today, REMIND_DAYS):
        kind = reminder_kind(case["next_deadline"], today)
        result = add_reminder(connection, case["case_id"], kind, case["next_deadline"])
        if result["status"] == "success":
            new_reminders.append(
                {
                    "case_id": case["case_id"],
                    "apartment": case["apartment"],
                    "description": case["description"],
                    "kind": kind,
                    "deadline": case["next_deadline"],
                }
            )
    return new_reminders


def reminder_text(reminder):
    """Turn a reminder into one line for the manager.

    Args:
        reminder: One dict from get_reminders.

    Returns:
        A line of text, with a long description cut short.
    """
    task = "certify the repair" if reminder["status"] == "fixed" else "repair"
    apartment = reminder.get("apartment", "") or "unknown"
    description = shorten(reminder["description"], 60, placeholder="...")
    return f"- Case {reminder['case_id']} (apartment {apartment}): {task} {KIND_TEXT[reminder['kind']]}, deadline {reminder['deadline']}. {description}"
