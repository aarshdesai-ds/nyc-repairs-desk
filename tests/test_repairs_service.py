"""Integration tests: a tenant message goes in, and cases come out.

They run the real workflow and a real (temporary) database. Only the
model is fake, and the real .env file is never loaded.
"""

import asyncio
import json
import logging

import dotenv
import pytest
from google.adk import Workflow
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

from repairs_desk.cases import repairs_workflow
from repairs_desk.storage import database

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    from repairs_desk.cases import repairs_service
finally:
    dotenv.load_dotenv = _real_load_dotenv

MICE = "UNSANITARY CONDITION | PESTS | MICE"
SCALD = "PLUMBING | WATER SUPPLY | SCALDING HOT WATER"


def reply(problems=(), needs_details=False, special="none"):
    return json.dumps(
        {"problems": list(problems), "needs_details": needs_details, "special": special}
    )


class FakeModel(BaseLlm):
    answer: str
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.seen.append([p.text for c in llm_request.contents for p in c.parts])
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=self.answer)]))


@pytest.fixture(autouse=True)
def database_file(tmp_path, monkeypatch):
    """Use a temporary database, so no test can touch the real one."""
    path = tmp_path / "repairs.db"
    monkeypatch.setattr(repairs_service, "DATABASE_FILE", path)
    monkeypatch.setattr(repairs_workflow, "DATABASE_FILE", path)
    return path


def send(answer, source_id="msg-1", text="Help!", apartment="3B", seen=None):
    """Send one message through the real workflow, with a fixed model answer."""
    model = FakeModel(model="fake", answer=answer, seen=[])
    [(start, agent, *steps)] = repairs_workflow.repairs_workflow.edges
    workflow = Workflow(
        name="repairs_workflow", edges=[(start, agent.model_copy(update={"model": model}), *steps)]
    )
    runner = repairs_service.InMemoryRunner(agent=workflow, app_name=repairs_service.APP_NAME)
    message = {"source_id": source_id, "apartment": apartment, "text": text}
    cases = asyncio.run(repairs_service.handle_message(runner, message))
    if seen is not None:
        seen.extend(model.seen)
    return cases


def test_a_message_becomes_saved_cases(database_file):
    cases = send(reply([MICE, SCALD]), text="Mice, and the tap burns")
    assert [(c["problem_code"], c["status"], c["apartment"]) for c in cases] == [
        ("MICE", "awaiting_approval", "3B"),
        ("SCALDING HOT WATER", "approved", "3B"),
    ]
    assert {c["description"] for c in cases} == {"Mice, and the tap burns"}
    connection = database.connect(database_file)
    assert database.cases_for_message(connection, "tenant", "msg-1") == cases
    connection.close()


def test_the_model_sees_only_the_tenants_words():
    seen = []
    send(reply([MICE]), text="Mice again", apartment="SECRET-9Z", seen=seen)
    assert seen == [["Mice again"]]


def test_a_message_that_is_not_a_repair_creates_nothing():
    assert send(reply(special="not_a_repair")) == []


def test_a_gas_smell_reaches_a_person():
    [case] = send(reply(special="danger_not_listed"))
    assert (case["status"], case["urgency"]) == ("needs_review", "IMMEDIATE EMERGENCY")


@pytest.mark.parametrize(
    "answer", ['{"problems": [', "", "Sorry, I can't help", reply(special="fire")]
)
def test_a_failed_answer_still_creates_a_case(answer, caplog):
    with caplog.at_level(logging.ERROR, logger="repairs_service"):
        [case] = send(answer, text="My ceiling is about to drop")
    assert case["status"] == "needs_review"
    assert case["description"] == "My ceiling is about to drop"
    assert "msg-1" in caplog.text


def test_the_same_message_twice_makes_no_duplicates():
    assert send(reply([MICE, SCALD])) == send(reply([MICE, SCALD]))


def test_a_failure_on_a_repeat_does_not_add_or_change_cases():
    first = send(reply([SCALD]))
    assert send("") == first


def test_different_messages_get_different_cases():
    [first], [second] = send(reply([MICE]), "msg-1"), send(reply([MICE]), "msg-2", apartment="4C")
    assert first["case_id"] != second["case_id"]
    assert (first["apartment"], second["apartment"]) == ("3B", "4C")
