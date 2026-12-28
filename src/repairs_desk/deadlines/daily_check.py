import asyncio
import logging
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from repairs_desk.deadlines.deadline_checks import check_deadlines
from repairs_desk.storage.database import DATABASE_FILE, PROJECT_DIR, connect, create_tables
from repairs_desk.utils.config import config as app_config

NEW_YORK = ZoneInfo("America/New_York")
logger = logging.getLogger(__name__)
CHECK_SECONDS = app_config["deadlines"]["check_seconds"]


async def check_every_hour():
    """Run the deadline check now, and again every hour.

    A failed check is logged, and the next one still runs.
    """
    while True:
        try:
            await asyncio.to_thread(main)
        except Exception:
            logger.exception("The deadline check failed")
        await asyncio.sleep(CHECK_SECONDS)


def main():
    """Run today's deadline check on the real database.

    Returns:
        The list of new reminders from check_deadlines.
    """
    today = datetime.now(NEW_YORK).date()
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        reminders = check_deadlines(connection, today)
    logger.info("Deadline check for %s: %d new reminders", today, len(reminders))
    for reminder in reminders:
        logger.warning(
            "Case %s (apartment %s) is %s, deadline %s",
            reminder["case_id"],
            reminder["apartment"],
            reminder["kind"],
            reminder["deadline"],
        )
    return reminders


if __name__ == "__main__":
    log_file = PROJECT_DIR / "logs" / "daily_check.log"
    log_file.parent.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
    )
    try:
        main()
    except Exception:
        logger.exception("The deadline check failed")
        raise SystemExit(1)
