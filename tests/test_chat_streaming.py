"""Tests for the streamed tenant chat. The real model is never called."""

import asyncio
import json

import pytest
from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.api import app as api
from repairs_desk.api import message_limit
from repairs_desk.chat import tenant_chat

TENANT = {"user_id": 2, "apartment": "3B"}
REPORTING = {"type": "status", "text": "Reporting the problem…"}


def words(text, thought=None):
    return types.Part(text=text, thought=thought)


def call(name):
    return types.Part(function_call=types.FunctionCall(name=name, args={}))


class FakeModel(BaseLlm):
    """Each turn is a list of (part or parts, is it only a small bit), or an error."""

    model: str = "fake"
    turns: list
    streamed: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.streamed.append(stream)
        for item in self.turns[len(self.streamed) - 1]:
            if isinstance(item, Exception):
                raise item
            part, partial = item
            parts = part if isinstance(part, list) else [part]
            yield LlmResponse(content=types.Content(role="model", parts=parts), partial=partial)


@pytest.fixture
def saved():
    return []


@pytest.fixture
def make_runner(saved):
    def make_runner(*turns):
        async def report_problem() -> dict:
            """Report a problem."""
            await asyncio.sleep(0.05)
            saved.append("report")
            return {"reply": "ok"}

        async def other_tool() -> dict:
            """Do something else."""
            return {"reply": "ok"}

        agent = LlmAgent(
            name="fake_agent",
            model=FakeModel(turns=list(turns), streamed=[]),
            tools=[report_problem, other_tool],
        )
        return InMemoryRunner(agent=agent, app_name=api.APP_NAME)

    return make_runner


REPORT = (
    [(call("report_problem"), False)],
    [(words("I made "), True), (words("a case."), True), (words("I made a case."), False)],
)


def updates_of(runner):
    async def collect():
        session = await runner.session_service.create_session(app_name=api.APP_NAME, user_id="2")
        updates = tenant_chat.stream_message(runner, "2", session.id, "hi")
        return [update async for update in updates]

    return asyncio.run(collect())


def test_the_updates_come_in_order_and_nothing_is_sent_twice(make_runner):
    runner = make_runner(*REPORT)
    assert updates_of(runner) == [
        REPORTING,
        {"type": "text", "text": "I made "},
        {"type": "text", "text": "a case."},
        {"type": "done", "reply": "I made a case."},
    ]
    assert runner.agent.model.streamed == [True, True], "the model must be asked to stream"


def test_the_models_thinking_is_never_shown(make_runner):
    turn = [(words("secret plan", True), True), (words("Hello"), True), (words("Hello"), False)]
    assert updates_of(make_runner(turn)) == [
        {"type": "text", "text": "Hello"},
        {"type": "done", "reply": "Hello"},
    ]


def test_words_before_a_tool_call_are_not_the_reply(make_runner):
    turns = ([(words("Let me see."), True), *REPORT[0]], REPORT[1])
    updates = updates_of(make_runner(*turns))
    assert updates[:2] == [{"type": "text", "text": "Let me see."}, REPORTING]
    assert updates[-1]["reply"] == "I made a case."


def test_a_tool_call_that_is_still_being_written_is_not_mentioned_twice(make_runner):
    turns = ([(call("report_problem"), True), *REPORT[0]], REPORT[1])
    assert updates_of(make_runner(*turns)).count(REPORTING) == 1


def test_words_sent_with_a_tool_call_do_not_replace_the_safety_text(make_runner):
    both = [([words("Let me see."), call("report_problem")], False)]
    updates = updates_of(make_runner(both, [([], False)]))
    assert updates[-1] == {"type": "done", "reply": tenant_chat.ERROR_TEXT}


@pytest.mark.parametrize("last", [words("  \n"), []])
def test_an_empty_reply_becomes_the_safety_text(make_runner, last):
    assert updates_of(make_runner([(last, False)])) == [
        {"type": "done", "reply": tenant_chat.ERROR_TEXT}
    ]


def test_a_tool_without_a_progress_text_is_not_mentioned(make_runner):
    turns = ([(call("other_tool"), False)], [(words("Done."), False)])
    assert updates_of(make_runner(*turns)) == [{"type": "done", "reply": "Done."}]


def test_every_tool_the_tenant_agent_has_gets_a_progress_text():
    assert {tool.__name__ for tool in api.tenant_agent.tools} == set(tenant_chat.PROGRESS)


async def start_chat():
    return await api.chat(api.ChatForm(chat_id="abc", message=" gas! "), TENANT)


@pytest.fixture
def use_runner(monkeypatch, make_runner):
    monkeypatch.setattr(message_limit, "_sent", {})
    monkeypatch.setattr(api, "running_chats", set())

    def use_runner(*turns):
        monkeypatch.setattr(api, "runner", make_runner(*turns))

    return use_runner


def test_the_page_gets_one_update_on_each_line(use_runner):
    use_runner(*REPORT)

    async def read():
        response = await start_chat()
        return response, [line async for line in response.body_iterator]

    response, lines = asyncio.run(read())
    assert all(line.endswith("\n") and line.count("\n") == 1 for line in lines)
    assert [json.loads(line)["type"] for line in lines] == ["status", "text", "text", "done"]
    assert response.media_type == "application/x-ndjson"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"


def test_updates_are_sent_while_the_agent_is_still_working(use_runner, saved):
    use_runner(*REPORT)

    async def read_first():
        lines = (await start_chat()).body_iterator
        first = json.loads(await anext(lines))
        saved_by_then = list(saved)
        async for _ in lines:
            pass
        return first, saved_by_then

    assert asyncio.run(read_first()) == (REPORTING, [])
    assert saved == ["report"]


def test_closing_the_page_does_not_lose_the_report(use_runner, saved):
    use_runner(*REPORT)

    async def close_early():
        lines = (await start_chat()).body_iterator
        await anext(lines)
        await lines.aclose()
        assert saved == [] and len(api.running_chats) == 1
        await asyncio.wait_for(asyncio.gather(*api.running_chats), 5)
        await asyncio.sleep(0)

    asyncio.run(close_early())
    assert saved == ["report"]
    assert api.running_chats == set(), "a finished chat must not be kept"


def test_a_failure_halfway_still_ends_with_the_safety_text(use_runner):
    use_runner([(words("Half a "), True), RuntimeError("secret details")])

    async def read():
        return [line async for line in (await start_chat()).body_iterator]

    lines = asyncio.run(asyncio.wait_for(read(), 5))
    assert [json.loads(line) for line in lines] == [
        {"type": "text", "text": "Half a "},
        {"type": "done", "reply": api.ERROR_TEXT},
    ]
