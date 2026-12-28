"""Tests for manager_chat.py. The model is never called, the database is
temporary, and the real .env file is never loaded."""

import asyncio
from contextlib import closing
from datetime import date

import dotenv
import pytest

from repairs_desk.auth import auth
from repairs_desk.deadlines.deadline_checks import check_deadlines, reminder_text
from repairs_desk.storage import database

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    from repairs_desk.chat import manager_chat
finally:
    dotenv.load_dotenv = _real_load_dotenv

PASSWORD = "correct horse battery"
REMINDER = {
    "case_id": 6,
    "apartment": "2C",
    "description": "Repair the peeling paint.",
    "status": "approved",
    "kind": "overdue",
    "deadline": "2027-01-13",
    "created_at": "x",
}


@pytest.mark.parametrize(
    "changes, line",
    [
        (
            {},
            "- Case 6 (apartment 2C): repair OVERDUE, deadline 2027-01-13. Repair the peeling paint.",
        ),
        (
            {"status": "fixed", "kind": "due_soon"},
            "- Case 6 (apartment 2C): certify the repair due soon, deadline 2027-01-13. Repair the peeling paint.",
        ),
        (
            {"apartment": None, "kind": "due_today"},
            "- Case 6 (apartment unknown): repair due today, deadline 2027-01-13. Repair the peeling paint.",
        ),
    ],
)
def test_reminder_text(changes, line):
    assert reminder_text({**REMINDER, **changes}) == line


def test_a_long_description_stays_on_one_short_line():
    line = reminder_text({**REMINDER, "description": "Peeling paint\n" * 20})
    assert "\n" not in line and line.endswith("...") and len(line) < 130


@pytest.fixture
def play(tmp_path, monkeypatch, capsys):
    """Run the chat as one user, and return everything it printed."""
    path = tmp_path / "test.db"
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        auth.create_user(connection, "manager@example.com", PASSWORD, "manager")
        auth.create_user(connection, "tenant@example.com", PASSWORD, "tenant", "3B")
    monkeypatch.setattr(manager_chat, "DATABASE_FILE", path)

    def run(email, password=PASSWORD, messages=(), due=False):
        if due:
            with closing(database.connect(path)) as connection:
                database.create_case(
                    connection,
                    {
                        "source": "city",
                        "source_id": "1",
                        "description": "peeling paint",
                        "apartment": "2C",
                        "correct_by": date(2027, 1, 13),
                    },
                )
                check_deadlines(connection, date(2027, 1, 14))
        answers = iter([email, *messages, "quit"])
        monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
        monkeypatch.setattr(manager_chat.getpass, "getpass", lambda prompt: password)
        capsys.readouterr()
        asyncio.run(manager_chat.main())
        return capsys.readouterr().out.splitlines()

    return run


WELCOME = "Hi! Ask me about your repair cases, or type quit to leave."


def test_the_manager_sees_reminders_before_typing(play):
    assert play("manager@example.com") == [WELCOME]
    assert play("manager@example.com", due=True) == [
        WELCOME,
        "Deadlines that need your attention:",
        "- Case 1 (apartment 2C): repair OVERDUE, deadline 2027-01-13. peeling paint",
    ]


def test_nobody_else_sees_them(play):
    assert play("tenant@example.com", due=True) == [
        "This assistant is for the manager. Please use a manager account."
    ]
    assert play("manager@example.com", password="wrong password") == [
        "The email or password is wrong."
    ]


def test_a_failed_message_does_not_end_the_chat(play, monkeypatch):
    async def send(runner, user_id, session_id, text):
        assert user_id == "1"
        if text == "break":
            raise RuntimeError("model down")
        return f"You said {text}"

    monkeypatch.setattr(manager_chat, "send_message", send)
    assert play("manager@example.com", messages=["break", " ", "hello"]) == [
        WELCOME,
        f"Assistant: {manager_chat.ERROR_TEXT}",
        "Assistant: You said hello",
    ]
