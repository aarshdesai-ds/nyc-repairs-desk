from datetime import datetime
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def local_time(text):
    """Turn a saved UTC time into New York time, e.g. "2026-12-25 22:08"."""
    return datetime.fromisoformat(text).astimezone(NEW_YORK).strftime("%Y-%m-%d %H:%M")
