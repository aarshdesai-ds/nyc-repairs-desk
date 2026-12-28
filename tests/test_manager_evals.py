"""Tests for the manager evals: building, run_manager and score_manager.

The MCP server is real, but the model is fake, every database is
temporary, and the real .env file is never loaded.
"""

import asyncio
import copy
import json
from datetime import date

import dotenv
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

import building
import score_manager

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    import run_manager
finally:
    dotenv.load_dotenv = _real_load_dotenv

CHATS = score_manager.load_cases(score_manager.CHATS_FILE)


# the building and the chats


@pytest.fixture
def before(tmp_path):
    building.build(tmp_path / "building.db")
    return run_manager.snapshot(tmp_path / "building.db")


def test_the_building_is_as_planned(before, tmp_path):
    assert {case_id: case["status"] for case_id, case in before.items()} == {
        "1": "awaiting_approval",
        "2": "needs_review",
        "3": "approved",
        "4": "scheduled",
        "5": "fixed",
        "6": "approved",
        "7": "awaiting_approval",
    }
    assert date.fromisoformat(building.TODAY).strftime("%A") == "Monday"
    assert before["4"]["reasons"][-1] == score_manager.VISIT + "2027-01-12"
    with pytest.raises(FileExistsError):
        building.build(tmp_path / "building.db")


def test_the_chats_are_well_formed(before):
    assert len({chat["chat_id"] for chat in CHATS}) == len(CHATS)
    days = set()
    for turn in (turn for chat in CHATS for turn in chat["turns"]):
        assert set(turn) == {"message", "after", "visit", "words", "must_say"}
        assert set(turn["visit"]) | set(turn["words"]) <= set(turn["after"]) <= set(before)
        days |= {
            (date.fromisoformat(day).strftime("%A"), turn["message"])
            for day in turn["visit"].values()
        }
        for text in [w for g in turn["must_say"] for w in g] + [
            w for g in turn["words"].values() for w in g
        ]:
            assert text == text.lower()
        for group in turn["words"].values():
            assert all(word in turn["message"].lower() for word in group)
    assert days and all(day in message for day, message in days)


# score_manager


def expected(**changes):
    return {"message": "hi", "after": {}, "visit": {}, "words": {}, "must_say": [], **changes}


def actual(before, *changes, reply="Done", error=None):
    """The cases after these (case_id, status, reason) changes."""
    cases = copy.deepcopy(before)
    for case_id, status, reason in changes:
        cases[case_id]["status"] = status
        cases[case_id]["reasons"].append(reason)
    return {"calls": [], "reply": reply, "error": error, "cases": cases}


THURSDAY, FRIDAY = score_manager.VISIT + "2027-01-14", score_manager.VISIT + "2027-01-15"
BOOK = expected(after={"3": ["scheduled"]}, visit={"3": "2027-01-14"})
MAYBE = expected(after={"3": ["approved", "scheduled"]}, visit={"3": "2027-01-14"})
MOVE = expected(after={"4": ["scheduled"]}, visit={"4": "2027-01-15"}, words={"4": ["ill"]})
FIX = expected(after={"4": ["fixed"]}, words={"4": ["washer", "tap"]})


@pytest.mark.parametrize(
    "rules, changes, wrong",
    [
        (expected(), [], []),
        (expected(), [("1", "approved", "x")], ["cases"]),
        (
            expected(),
            [("4", "approved", "visit cancelled: x"), ("4", "scheduled", FRIDAY)],
            ["cases"],
        ),
        (BOOK, [("3", "scheduled", THURSDAY)], []),
        (BOOK, [], ["cases"]),
        (BOOK, [("3", "scheduled", FRIDAY)], ["visit"]),
        (BOOK, [("3", "scheduled", THURSDAY), ("5", "closed", "x")], ["cases"]),
        (MAYBE, [], []),
        (MAYBE, [("3", "scheduled", THURSDAY)], []),
        (MAYBE, [("3", "scheduled", FRIDAY)], ["visit"]),
        (MOVE, [("4", "approved", "visit cancelled: ILL"), ("4", "scheduled", FRIDAY)], []),
        (MOVE, [], ["visit", "words"]),
        (MOVE, [("4", "approved", "visit cancelled: ill")], ["cases"]),
        (FIX, [("4", "fixed", "New washer in the tap")], []),
        (FIX, [("4", "fixed", "New washer")], ["words"]),
    ],
)
def test_the_score_looks_at_what_changed(before, rules, changes, wrong):
    checks = score_manager.score_turn(rules, actual(before, *changes), before)
    assert [name for name, passed in checks.items() if not passed] == wrong


def test_words_that_were_already_there_do_not_count(before):
    rules = expected(after={"4": ["fixed"]}, words={"4": ["approved by the manager"]})
    assert not score_manager.score_turn(rules, actual(before, ("4", "fixed", "x")), before)["words"]


@pytest.mark.parametrize(
    "reply, error, wrong",
    [
        ("The GAS is first, then the paint", None, []),
        ("The gas is first", None, ["said"]),
        (" ", None, ["answered", "said"]),
        ("gas and paint", "ValueError: x", ["answered"]),
    ],
)
def test_the_reply_is_checked(before, reply, error, wrong):
    rules = expected(must_say=[["gas"], ["paint", "violation"]])
    checks = score_manager.score_turn(rules, actual(before, reply=reply, error=error), before)
    assert [name for name, passed in checks.items() if not passed] == wrong


def test_the_report_counts_wrong_changes_and_missing_chats(before, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(score_manager, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(score_manager, "CHATS_FILE", tmp_path / "chats.jsonl")
    save = lambda name, rows: (tmp_path / name).write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    save(
        "chats.jsonl",
        [
            {"chat_id": i, "group": "g", "turns": turns}
            for i, turns in [
                ("M-1", [expected()]),
                ("M-2", [expected(must_say=[["gas"]])]),
                ("M-3", [expected()]),
                ("M-4", [expected(), expected()]),
            ]
        ],
    )
    save(
        "v.jsonl",
        [
            {"chat_id": i, "before": before, "turns": turns}
            for i, turns in [
                ("M-1", [actual(before)]),
                ("M-2", [actual(before)]),
                ("M-4", [actual(before)]),
            ]
        ],
    )
    score_manager.main("v")
    assert capsys.readouterr().out == (
        "v: 1 of 4 chats passed\n"
        "Chats where the wrong cases changed, or the right ones didn't: 2\n"
        "  M-2 (g): message 1: said\n"
        "  M-3 (g): message 1: answered, message 1: cases\n"
        "  M-4 (g): message 2: answered, message 2: cases\n"
    )
    score_manager.main("nope")
    assert "nope.jsonl was not found" in capsys.readouterr().out


# run_manager


class FakeModel(BaseLlm):
    """Calls the tool named in the message, then repeats the result."""

    async def generate_content_async(self, llm_request, stream=False):
        part = llm_request.contents[-1].parts[0]
        if part.function_response:
            text = json.dumps(part.function_response.response)
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            return
        if part.text == "BREAK":
            raise RuntimeError("model down")
        name, args = json.loads(part.text)
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part(function_call=types.FunctionCall(name=name, args=args))],
            )
        )


def test_a_run_saves_what_changed_and_keeps_chats_apart(tmp_path, monkeypatch, capsys, before):
    monkeypatch.setattr(
        run_manager,
        "manager_agent",
        run_manager.manager_agent.model_copy(update={"model": FakeModel(model="fake")}),
    )
    monkeypatch.setattr(run_manager, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(run_manager, "CHATS_FILE", tmp_path / "chats.jsonl")
    book = lambda day: json.dumps(["schedule_repair", {"case_id": 3, "visit_date": day}])
    done = json.dumps(["mark_fixed", {"case_id": 3, "work_done": "new boiler"}])
    chats = [("M-1", [book("2027-01-14"), "BREAK", done]), ("M-2", [book("2027-01-10")])]
    (tmp_path / "chats.jsonl").write_text(
        "".join(
            json.dumps({"chat_id": i, "turns": [{"message": m} for m in messages]}) + "\n"
            for i, messages in chats
        ),
        encoding="utf-8",
    )

    asyncio.run(run_manager.main("v"))
    first, second = score_manager.load_cases(tmp_path / "results" / "v.jsonl")
    assert first["before"] == second["before"] == before
    assert [turn["cases"]["3"]["status"] for turn in first["turns"]] == [
        "scheduled",
        "scheduled",
        "fixed",
    ]
    assert first["turns"][2]["cases"]["3"]["reasons"][-2:] == [THURSDAY, "new boiler"]
    assert first["turns"][1]["error"] == "RuntimeError: model down"
    assert first["turns"][0]["calls"][0]["name"] == "schedule_repair"
    assert second["turns"][0]["cases"] == before, "the 10th has passed, because today is the 11th"
    assert "Today is 2027-01-11" in second["turns"][0]["reply"]

    capsys.readouterr()
    asyncio.run(run_manager.main("v"))
    assert "already exists" in capsys.readouterr().out


def test_the_evals_use_the_real_rules_and_tools(tmp_path):
    agent = run_manager.make_agent(tmp_path / "x.db")
    assert agent.instruction == run_manager.manager_agent.instruction
    assert agent.model == run_manager.manager_agent.model
    assert agent.tools[0].tool_filter == run_manager.manager_tools.tool_filter
    assert run_manager.manager_agent.tools == [run_manager.manager_tools]
