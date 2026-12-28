"""Tests for daily_check.py, on a temporary database."""

import logging
from contextlib import closing
from datetime import date, datetime, timezone

import pytest

import daily_check
import database


@pytest.fixture
def path(tmp_path, monkeypatch):
    """A new database, at 9 pm in New York on 11 January, already the 12th in UTC."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 12, 2, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(daily_check, "datetime", Clock)
    monkeypatch.setattr(daily_check, "DATABASE_FILE", tmp_path / "test.db")
    return tmp_path / "test.db"


def test_the_check_saves_and_logs_reminders_for_new_yorks_date(path, caplog):
    caplog.set_level(logging.INFO)
    assert daily_check.main() == [], "it must work on a brand new database"
    with closing(database.connect(path)) as connection:
        database.create_case(connection, {"source": "city", "source_id": "1", "description": "paint",
                                          "apartment": "2C", "correct_by": date(2027, 1, 11)})
    caplog.clear()
    assert [reminder["kind"] for reminder in daily_check.main()] == ["due_today"]
    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("INFO", "Deadline check for 2027-01-11: 1 new reminders"),
        ("WARNING", "Case 1 (apartment 2C) is due_today, deadline 2027-01-11")]
    assert daily_check.main() == [], "the reminder was saved, so it does not come again"


def test_a_failed_check_is_not_hidden(path, monkeypatch):
    def broken(connection, today):
        raise RuntimeError("database locked")
    monkeypatch.setattr(daily_check, "check_deadlines", broken)
    with pytest.raises(RuntimeError):
        daily_check.main()
