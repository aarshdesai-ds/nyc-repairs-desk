"""Tests for the tenant chat in api.py. The real model is never called."""

import asyncio
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.agents import tenant_tools
from repairs_desk.api import app as api
from repairs_desk.api import login_api, message_limit
from repairs_desk.auth import auth
from repairs_desk.storage import database

PASSWORD = "correct horse battery"


class FakeModel(BaseLlm):
    """Looks up the tenant's cases, then repeats what it was given."""

    model: str = "fake"
    broken: bool = False

    async def generate_content_async(self, llm_request, stream=False):
        if self.broken:
            raise RuntimeError("secret details")
        parts = [part for content in llm_request.contents for part in content.parts]
        said = [
            part.text
            for content in llm_request.contents
            if content.role == "user"
            for part in content.parts
            if part.text
        ]
        answer = parts[-1].function_response
        if answer is None:
            part = types.Part(function_call=types.FunctionCall(name="get_my_cases", args={}))
        else:
            part = types.Part(
                text=f"said {said}, cases {[case['message'] for case in answer.response['cases']]}"
            )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.fixture
def model():
    return FakeModel()


@pytest.fixture(autouse=True)
def runner(monkeypatch, model):
    agent = api.tenant_agent.clone(update={"model": model})
    runner = InMemoryRunner(agent=agent, app_name=api.APP_NAME)
    monkeypatch.setattr(api, "runner", runner)
    return runner


@pytest.fixture
def log_in(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    for module in (api, login_api, tenant_tools):
        monkeypatch.setattr(module, "DATABASE_FILE", path)
    monkeypatch.setattr(login_api, "_attempts", {})
    monkeypatch.setattr(message_limit, "_sent", {})
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        for name, apartment in (("ana", "3B"), ("bob", "1A")):
            auth.create_user(connection, f"{name}@example.com", PASSWORD, "tenant", apartment)
            database.create_case(
                connection,
                {
                    "source": "tenant",
                    "source_id": name,
                    "apartment": apartment,
                    "description": f"{name}'s sink",
                },
            )

    def log_in(name):
        client = TestClient(api.app, base_url="https://testserver")
        assert (
            client.post(
                "/login", json={"email": f"{name}@example.com", "password": PASSWORD}
            ).status_code
            == 200
        )
        return lambda message, chat_id="abc", **more: client.post(
            "/chat", json={"chat_id": chat_id, "message": message, **more}
        )

    return log_in


def read_reply(answer):
    """The whole reply, from the last line of a streamed answer."""
    updates = [json.loads(line) for line in answer.text.splitlines()]
    assert [update["type"] for update in updates].count("done") == 1
    assert updates[-1]["type"] == "done"
    return updates[-1]["reply"]


def open_chat(*args):
    return asyncio.run(api.open_chat(*args))


def test_a_chat_is_started_once_and_then_found_again(runner):
    first = open_chat("2", "3B", "abc")
    assert (first.id, first.user_id, first.state) == ("abc", "2", {"apartment": "3B"})
    assert open_chat("2", "3B", "abc").id == "abc"
    assert open_chat("2", "3B", "new visit").id == "new visit"
    assert set(runner.session_service.sessions[api.APP_NAME]["2"]) == {"abc", "new visit"}


def test_a_copied_chat_id_opens_a_new_chat_not_the_other_tenants():
    open_chat("2", "3B", "abc")
    other = open_chat("3", "1A", "abc")
    assert (other.user_id, other.state) == ("3", {"apartment": "1A"})


def test_the_agent_remembers_the_chat_and_sees_the_tenants_own_cases(log_in):
    ana = log_in("ana")
    first = ana("hello")
    assert first.status_code == 200
    assert read_reply(first) == """said ['hello'], cases ["ana's sink"]"""
    assert "said ['hello', 'and now?']" in read_reply(ana("and now?"))
    assert "said ['fresh start']" in read_reply(ana("fresh start", chat_id="another visit"))


def test_a_tenant_cannot_reach_another_tenants_chat_or_cases(log_in):
    log_in("ana")("my secret")
    answer = log_in("bob")(
        "hi", user_id="1", apartment="3B", user={"user_id": 1, "apartment": "3B"}
    )
    assert read_reply(answer) == """said ['hi'], cases ["bob's sink"]"""


def test_a_message_that_cannot_be_used_never_reaches_the_agent(log_in, runner):
    ana = log_in("ana")
    blank = ana("  \n ")
    assert (blank.status_code, blank.json()) == (400, {"detail": "Please type a message."})
    assert [
        ana("x" * 2001).status_code,
        ana("hi", chat_id="").status_code,
        ana("hi", chat_id="x" * 65).status_code,
    ] == [422] * 3
    assert not runner.session_service.sessions


def test_a_failure_still_gives_the_safety_text_and_no_details(log_in, model, caplog):
    ana = log_in("ana")
    model.broken = True
    answer = ana("hello")
    assert (answer.status_code, read_reply(answer)) == (200, api.ERROR_TEXT)
    assert "secret details" not in answer.text
    assert "911" in api.ERROR_TEXT
    assert "The tenant chat failed" in caplog.text
    model.broken = False
    assert "ana's sink" in read_reply(ana("still there?")), "the chat must keep working afterwards"


def test_too_many_messages_are_refused_with_the_safety_text(log_in, monkeypatch):
    monkeypatch.setattr(message_limit, "MAX_MESSAGES", 2)
    ana = log_in("ana")
    assert [ana(text).status_code for text in ("one", " ", "two")] == [200, 400, 200], (
        "a blank message does not count"
    )
    refused = ana("three", chat_id="a new visit")
    assert refused.status_code == 429 and "call 911 now" in refused.json()["detail"]
    assert log_in("bob")("hi").status_code == 200, "other tenants are not affected"
