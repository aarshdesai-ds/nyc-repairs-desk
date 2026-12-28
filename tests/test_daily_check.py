"""Tests for daily_check.py, on a temporary database."""

import asyncio
import logging
from contextlib import closing
from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from repairs_desk.deadlines import daily_check
from repairs_desk.storage import database


def no_internet(*args):
    raise AssertionError("a test tried to reach the city's website")


@pytest.fixture
def path(tmp_path, monkeypatch):
    """A new database, at 9 pm in New York on 11 January, already the 12th in UTC."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 12, 2, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(daily_check, "datetime", Clock)
    monkeypatch.setattr(daily_check, "DATABASE_FILE", tmp_path / "test.db")
    # No building unless a test sets one, whatever config.yaml says.
    monkeypatch.setattr(daily_check, "BUILDING_ID", "")
    monkeypatch.setattr(daily_check, "fetch_violations", no_internet)
    return tmp_path / "test.db"


def test_the_check_saves_and_logs_reminders_for_new_yorks_date(path, caplog):
    caplog.set_level(logging.INFO)
    assert daily_check.main() == [], "it must work on a brand new database"
    with closing(database.connect(path)) as connection:
        database.create_case(
            connection,
            {
                "source": "city",
                "source_id": "1",
                "description": "paint",
                "apartment": "2C",
                "correct_by": date(2027, 1, 11),
            },
        )
    caplog.clear()
    assert [reminder["kind"] for reminder in daily_check.main()] == ["due_today"]
    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("INFO", "Deadline check for 2027-01-11: 1 new reminders"),
        ("WARNING", "Case 1 (apartment 2C) is due_today, deadline 2027-01-11"),
    ]
    assert daily_check.main() == [], "the reminder was saved, so it does not come again"


def test_a_failed_check_is_not_hidden(path, monkeypatch):
    def broken(connection, today):
        raise RuntimeError("database locked")

    monkeypatch.setattr(daily_check, "check_deadlines", broken)
    with pytest.raises(RuntimeError):
        daily_check.main()


def test_the_app_checks_at_once_and_every_hour_even_after_a_failure(monkeypatch, caplog):
    done = []

    def check():
        done.append("check")
        if len(done) == 1:
            raise RuntimeError("database locked")

    async def sleep(seconds):
        done.append(seconds)
        if done.count(3600) == 3:
            raise asyncio.CancelledError  # what happens when the app stops

    monkeypatch.setattr(daily_check, "main", check)
    monkeypatch.setattr(daily_check.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(daily_check.check_every_hour())
    assert done == ["check", 3600] * 3
    assert [record.getMessage() for record in caplog.records] == ["The deadline check failed"]


# ---------- city notices ----------

PAINT = {
    "violationid": "19500001",
    "class": "B",
    "ordernumber": "501",
    "apartment": "2C",
    "novdescription": "PAINT THE CEILING",
    "originalcorrectbydate": "2027-01-11T00:00:00.000",
    "originalcertifybydate": "2027-01-25T00:00:00.000",
}


@pytest.fixture
def city(path, monkeypatch):
    """A building with one open notice, due today. A test can change what the city says."""

    # These are the city's own words, so asking for "Closed" is an error.
    pretend = SimpleNamespace(asked=[], rows={"Open": [PAINT], "Close": []})

    def fetch(building_id, since, status="Open"):
        pretend.asked.append((building_id, since, status))
        return pretend.rows[status]

    monkeypatch.setattr(daily_check, "BUILDING_ID", "11708")
    monkeypatch.setattr(daily_check, "NOTICES_SINCE", date(2026, 1, 1))
    monkeypatch.setattr(daily_check, "fetch_violations", fetch)
    return pretend


def saved_cases(path):
    with closing(database.connect(path)) as connection:
        return database.find_cases(connection)


def test_a_new_notice_gets_its_reminder_in_the_same_run(path, city, caplog):
    caplog.set_level(logging.INFO)
    [reminder] = daily_check.main()
    assert (reminder["apartment"], reminder["kind"]) == ("2C", "due_today")
    assert city.asked == [
        ("11708", date(2026, 1, 1), "Open"),
        ("11708", date(2026, 1, 1), "Close"),
    ]
    assert "City notices: 1 new cases, 0 closed" in caplog.text


def test_the_next_run_adds_nothing(path, city, caplog):
    daily_check.main()
    caplog.set_level(logging.INFO)
    caplog.clear()
    assert daily_check.main() == []
    assert len(saved_cases(path)) == 1
    assert "City notices: 0 new cases, 0 closed" in caplog.text


@pytest.mark.parametrize("building_id", ["", None])
def test_no_building_means_the_city_is_not_asked(building_id, path, city, monkeypatch):
    monkeypatch.setattr(daily_check, "BUILDING_ID", building_id)
    assert daily_check.main() == []
    assert city.asked == []


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("offline"), httpx.ReadTimeout("slow"), ValueError("bad ID")]
)
def test_the_deadline_check_still_runs_when_the_city_fails(error, path, city, monkeypatch, caplog):
    def broken(*args):
        raise error

    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        database.create_case(
            connection,
            {
                "source": "city",
                "source_id": "1",
                "description": "paint",
                "correct_by": date(2027, 1, 11),
            },
        )
    monkeypatch.setattr(daily_check, "fetch_violations", broken)
    assert [reminder["case_id"] for reminder in daily_check.main()] == [1]
    assert "Could not get the city's violations" in caplog.text


def test_a_database_problem_is_not_blamed_on_the_city(path, city, monkeypatch):
    def broken(connection, violations):
        raise ValueError("database problem")

    monkeypatch.setattr(daily_check, "import_notices", broken)
    with pytest.raises(ValueError, match="database problem"):
        daily_check.main()


def test_update_notices_returns_the_new_cases(path, city):
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        [case] = daily_check.update_notices(connection)
    assert (case["source_id"], case["status"]) == ("19500001", "awaiting_approval")


def test_a_violation_the_city_closed_stops_its_reminders(path, city, caplog):
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        daily_check.import_notices(connection, [PAINT])
    city.rows = {"Open": [], "Close": [PAINT]}
    caplog.set_level(logging.INFO)
    assert daily_check.main() == [], "it closes before the reminders are made"
    assert [case["status"] for case in saved_cases(path)] == ["closed"]
    assert "City notices: 0 new cases, 1 closed" in caplog.text


def test_a_violation_that_closes_between_the_two_requests_ends_up_closed(path, city):
    city.rows = {"Open": [PAINT], "Close": [PAINT]}
    assert daily_check.main() == []
    assert [case["status"] for case in saved_cases(path)] == ["closed"]


def test_nothing_changes_if_only_half_the_answer_arrives(path, city, monkeypatch):
    def fetch(building_id, since, status="Open"):
        if status == "Close":
            raise httpx.ReadTimeout("slow")
        return [PAINT]

    monkeypatch.setattr(daily_check, "fetch_violations", fetch)
    assert daily_check.main() == []
    assert saved_cases(path) == []
