"""Tests for evals/run_intake.py. A fake model stands in for Gemini, so
nothing is sent anywhere, and the real .env file is never loaded."""

import asyncio
import json

import dotenv
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    import run_intake
finally:
    dotenv.load_dotenv = _real_load_dotenv

GOOD = {"problems": ["PLUMBING | TOILET | NO WATER"], "needs_details": False, "special": "none"}
CASES = [
    {
        "case_id": "P-001",
        "message": "My toilet has no water \u2013 since 9pm",
        "notes": "SECRET ANSWER",
    },
    {"case_id": "P-002", "message": "BREAK", "notes": "SECRET ANSWER"},
    {"case_id": "P-003", "message": "The toilet again", "notes": "SECRET ANSWER"},
]


class FakeModel(BaseLlm):
    """Gives a fixed answer, or a broken one if the message is BREAK."""

    answer: str = json.dumps(GOOD)
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        texts = [part.text for content in llm_request.contents for part in content.parts]
        self.seen.append(texts)
        answer = '{"problems": [' if texts[-1] == "BREAK" else self.answer
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=answer)]))


@pytest.fixture
def model():
    return FakeModel(model="fake", seen=[])


@pytest.fixture
def cases_file(tmp_path):
    path = tmp_path / "hard.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in CASES), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def safe_setup(tmp_path, monkeypatch, model):
    """Swap in the fake model and a temporary results folder for every test."""
    fake_agent = run_intake.intake_agent.model_copy(update={"model": model})
    monkeypatch.setattr(run_intake, "intake_agent", fake_agent)
    monkeypatch.setattr(run_intake, "RESULTS_DIR", tmp_path / "results")


def ask(*messages):
    async def ask_all():
        runner = InMemoryRunner(agent=run_intake.intake_agent, app_name=run_intake.APP_NAME)
        return [await run_intake.ask_agent(runner, m) for m in messages]

    return asyncio.run(ask_all())


def saved(tmp_path, version="v1"):
    text = (tmp_path / "results" / f"{version}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_a_good_answer():
    assert ask("hello") == [{"status": "success", "result": GOOD}]


def test_a_broken_answer_is_a_failure_with_the_error_type():
    [answer] = ask("BREAK")
    assert answer["status"] == "failed"
    assert answer["reason"].startswith("ValidationError: ")


def test_an_answer_with_the_wrong_values_is_a_failure(model):
    model.answer = json.dumps({**GOOD, "special": "fire"})
    assert ask("hello")[0]["status"] == "failed"


def test_an_empty_answer_is_a_failure(model):
    model.answer = ""
    assert ask("hello") == [{"status": "failed", "reason": "the agent gave no answer"}]


def test_each_message_is_sent_unchanged_and_on_its_own(model):
    ask("  First ONE ", "second")
    assert model.seen == [["  First ONE "], ["second"]]


def test_main_saves_one_line_per_case_and_survives_a_failure(tmp_path, cases_file):
    asyncio.run(run_intake.main("v1", cases_file))
    lines = saved(tmp_path)
    assert [(line["case_id"], line["status"]) for line in lines] == [
        ("P-001", "success"),
        ("P-002", "failed"),
        ("P-003", "success"),
    ]
    assert lines[0]["result"] == GOOD
    assert lines[1]["reason"]


def test_main_only_shows_the_agent_the_message(model, cases_file):
    asyncio.run(run_intake.main("v1", cases_file))
    assert model.seen == [[case["message"]] for case in CASES]


def test_main_never_overwrites_an_earlier_run(tmp_path, model, cases_file, capsys):
    path = tmp_path / "results" / "v1.jsonl"
    path.parent.mkdir()
    path.write_text("earlier answers", encoding="utf-8")
    asyncio.run(run_intake.main("v1", cases_file))
    assert path.read_text(encoding="utf-8") == "earlier answers"
    assert model.seen == []
    assert "already exists" in capsys.readouterr().out


def test_main_can_save_a_second_version(tmp_path, cases_file):
    asyncio.run(run_intake.main("v1", cases_file))
    asyncio.run(run_intake.main("v2", cases_file))
    assert len(saved(tmp_path, "v2")) == len(CASES)


def test_a_mistyped_dataset_leaves_no_results_file(tmp_path):
    """An empty file would make the next try say it already exists."""
    with pytest.raises(FileNotFoundError):
        asyncio.run(run_intake.main("v1", tmp_path / "hrad.jsonl"))
    assert not (tmp_path / "results" / "v1.jsonl").exists()
