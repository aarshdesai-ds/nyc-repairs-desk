"""Tests for message_limit.py."""

import pytest

from repairs_desk.api import message_limit
from repairs_desk.api.message_limit import MAX_MESSAGES, WINDOW_SECONDS, allow_message


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    monkeypatch.setattr(message_limit, "_sent", {})


def test_each_tenant_has_their_own_limit():
    assert [allow_message("2", 100.0) for _ in range(MAX_MESSAGES + 2)] == [True] * MAX_MESSAGES + [
        False
    ] * 2
    assert allow_message("3", 100.0)


def test_each_message_stops_counting_after_the_window():
    allow_message("2", 0.0)
    assert all(allow_message("2", 600.0) for _ in range(MAX_MESSAGES - 1))
    assert not allow_message("2", WINDOW_SECONDS - 1.0)
    assert allow_message("2", float(WINDOW_SECONDS)), (
        "the first one is an hour old, and refused tries never count"
    )
    assert not allow_message("2", float(WINDOW_SECONDS))
    allow_message("2", 9.0 * WINDOW_SECONDS)
    assert len(message_limit._sent["2"]) == 1, "old times are thrown away"
