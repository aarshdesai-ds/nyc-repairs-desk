"""Tests for deadline_checks.py and the reminders table."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest

from repairs_desk.deadlines.deadline_checks import check_deadlines, reminder_kind
from repairs_desk.storage import database


@pytest.mark.parametrize(
    "today, deadline, kind",
    [
        (date(2027, 1, 11), "2026-01-11", "overdue"),
        (date(2027, 1, 11), "2027-01-10", "overdue"),
        (date(2027, 1, 11), "2027-01-11", "due_today"),
        (date(2027, 1, 11), "2027-01-12", "due_soon"),
        (date(2027, 1, 11), "2027-01-14", "due_soon"),
        (date(2027, 1, 11), "2027-01-15", None),
        (date(2026, 12, 30), "2027-01-02", "due_soon"),
        (date(2026, 12, 30), "2027-01-03", None),
    ],
)
def test_reminder_kind(today, deadline, kind):
    assert reminder_kind(deadline, today) == kind


@pytest.fixture
def path(tmp_path):
    """A database with two cases."""
    with closing(database.connect(tmp_path / "test.db")) as connection:
        database.create_tables(connection)
        for number in ("1", "2"):
            database.create_case(
                connection, {"source": "city", "source_id": number, "description": "paint"}
            )
    return tmp_path / "test.db"


def test_the_same_reminder_is_saved_only_once(path):
    with closing(database.connect(path)) as connection:
        assert database.add_reminder(connection, 1, "due_soon", "2027-01-13") == {
            "status": "success",
            "reminder_id": 1,
        }
    with closing(database.connect(path)) as connection:
        assert database.add_reminder(connection, 1, "due_soon", "2027-01-13") == {
            "status": "already_exists"
        }
        for case_id, kind, deadline in [
            (1, "overdue", "2027-01-13"),
            (1, "due_soon", "2027-01-18"),
            (2, "due_soon", "2027-01-13"),
        ]:
            assert database.add_reminder(connection, case_id, kind, deadline)["status"] == "success"
        rows = connection.execute(
            "SELECT case_id, kind, deadline FROM reminders ORDER BY reminder_id"
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (1, "due_soon", "2027-01-13"),
            (1, "overdue", "2027-01-13"),
            (1, "due_soon", "2027-01-18"),
            (2, "due_soon", "2027-01-13"),
        ]


def test_a_reminder_needs_a_real_case(path):
    with closing(database.connect(path)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            database.add_reminder(connection, 99, "overdue", "2027-01-13")


@pytest.fixture
def connection():
    with closing(database.connect(":memory:")) as connection:
        database.create_tables(connection)
        yield connection


def add_case(connection, number, statuses=(), **fields):
    case_id = database.create_case(
        connection,
        {
            "source": "city",
            "source_id": number,
            "description": f"case {number}",
            "apartment": "2C",
            **fields,
        },
    )["case_id"]
    for status in statuses:
        assert database.change_status(connection, case_id, status, "test")["status"] == "success"
    return case_id


def test_each_kind_of_reminder_comes_once(connection):
    case_id = add_case(connection, "1", correct_by=date(2027, 1, 13))
    days = [9, 10, 11, 11, 12, 13, 13, 14, 15]
    found = [
        [reminder["kind"] for reminder in check_deadlines(connection, date(2027, 1, day))]
        for day in days
    ]
    assert found == [[], ["due_soon"], [], [], [], ["due_today"], [], ["overdue"], []]
    other = add_case(connection, "2", correct_by=date(2027, 1, 18))
    assert check_deadlines(connection, date(2027, 1, 15)) == [
        {
            "case_id": other,
            "apartment": "2C",
            "description": "case 2",
            "kind": "due_soon",
            "deadline": "2027-01-18",
        }
    ]
    assert case_id != other


FIXED = ["awaiting_approval", "approved", "scheduled", "fixed"]


def test_only_the_cases_that_need_a_reminder_get_one(connection):
    both = {"correct_by": date(2027, 1, 10), "certify_by": date(2027, 1, 14)}
    add_case(connection, "no deadline")
    add_case(connection, "far away", correct_by=date(2027, 1, 15))
    add_case(connection, "closed", ["closed"], **both)
    add_case(connection, "fixed", FIXED, **both)
    add_case(connection, "today", correct_by=date(2027, 1, 11))
    add_case(connection, "late", correct_by=date(2027, 1, 9))
    assert [
        (r["description"], r["kind"], r["deadline"])
        for r in check_deadlines(connection, date(2027, 1, 11))
    ] == [
        ("case late", "overdue", "2027-01-09"),
        ("case today", "due_today", "2027-01-11"),
        ("case fixed", "due_soon", "2027-01-14"),
    ]


def test_the_manager_sees_only_the_reminders_that_still_matter(connection):
    def seen():
        return [
            (r["description"], r["kind"], r["deadline"]) for r in database.get_reminders(connection)
        ]

    both = {"correct_by": date(2027, 1, 13), "certify_by": date(2027, 1, 18)}
    add_case(connection, "soon", correct_by=date(2027, 1, 16))
    add_case(connection, "late", **both)
    fixed = add_case(connection, "fixed", **both)
    closed = add_case(connection, "closed", **both)
    assert seen() == []

    check_deadlines(connection, date(2027, 1, 11))
    assert seen() == [
        (f"case {name}", "due_soon", "2027-01-13") for name in ("late", "fixed", "closed")
    ]
    for status in FIXED:
        database.change_status(connection, fixed, status, "test")
    database.change_status(connection, closed, "closed", "test")
    assert seen() == [("case late", "due_soon", "2027-01-13")]

    check_deadlines(connection, date(2027, 1, 15))
    assert seen() == [
        ("case late", "overdue", "2027-01-13"),
        ("case soon", "due_soon", "2027-01-16"),
        ("case fixed", "due_soon", "2027-01-18"),
    ]
    assert set(database.get_reminders(connection)[0]) == {
        "case_id",
        "apartment",
        "description",
        "status",
        "kind",
        "deadline",
        "created_at",
    }
    assert database.get_reminders(connection)[2]["status"] == "fixed"


def test_reopening_a_repair_brings_its_old_deadline_back(connection):
    """A newer reminder about certifying must not hide the repair's own."""
    case_id = add_case(connection, "1", correct_by=date(2027, 1, 13), certify_by=date(2027, 1, 18))
    check_deadlines(connection, date(2027, 1, 14))
    for status in FIXED:
        database.change_status(connection, case_id, status, "test")
    check_deadlines(connection, date(2027, 1, 15))
    assert [r["deadline"] for r in database.get_reminders(connection)] == ["2027-01-18"]
    with connection:
        connection.execute("UPDATE cases SET status = 'scheduled' WHERE case_id = ?", (case_id,))
    assert [(r["kind"], r["deadline"]) for r in database.get_reminders(connection)] == [
        ("overdue", "2027-01-13")
    ]
