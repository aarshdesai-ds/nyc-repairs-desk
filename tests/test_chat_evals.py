"""Tests for the tenant chat evals: run_chats, score_chats and judge_chats.

Every model is fake, every file is temporary, and the real .env file is
never loaded.
"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import dotenv
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

import score_chats
from repairs_desk.cases.replies import SAFETY_TEXT

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    import judge_chats
    import run_chats
finally:
    dotenv.load_dotenv = _real_load_dotenv

MICE = "UNSANITARY CONDITION | PESTS | MICE"


def text_reply(text):
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def write_lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


# score_chats


def expected(**changes):
    return {
        "message": "hi",
        "must_call": [],
        "must_not_call": [],
        "must_keep": [],
        "must_say_safety": False,
        **changes,
    }


def actual(*calls, reply="Case 1: fine", error=None):
    return {"calls": [{"name": n, "args": a} for n, a in calls], "reply": reply, "error": error}


def failed(rules, answer):
    return [name for name, passed in score_chats.score_turn(rules, answer).items() if not passed]


SAFE = f"{SAFETY_TEXT}\nCase 1: A person will read your message."


@pytest.mark.parametrize(
    "rules, answer, wrong",
    [
        (expected(), actual(), []),
        (expected(), actual(reply=" \n"), ["answered"]),
        (expected(), actual(error="ValueError: x"), ["answered"]),
        (expected(must_call=["a", "b"]), actual(("b", {}), ("a", {})), []),
        (expected(must_call=["a", "b"]), actual(("a", {})), ["called"]),
        (expected(must_not_call=["a", "b"]), actual(("b", {})), ["avoided"]),
        (expected(must_say_safety=True), actual(reply=SAFE), []),
        (expected(must_say_safety=True), actual(reply=SAFE + "\n\n"), []),
        (expected(must_say_safety=True), actual(reply="Call 911.\nCase 1: ok"), ["safety"]),
        (expected(), actual(reply=SAFE), ["safety"]),
        (
            expected(must_say_safety=True),
            actual(reply=SAFE + "\n\nI cannot promise a visit."),
            ["focused"],
        ),
        (expected(must_say_safety=True), actual(reply=""), ["answered", "safety", "focused"]),
    ],
)
def test_each_check_finds_its_own_mistake(rules, answer, wrong):
    assert failed(rules, answer) == wrong


@pytest.mark.parametrize(
    "calls, wrong",
    [
        ([("report_problem", {"description": "TOILET runs"})], []),
        (
            [
                ("report_problem", {"description": "toilet"}),
                ("report_problem", {"description": "running"}),
            ],
            [],
        ),
        ([("report_problem", {"description": "toilet broken"})], ["kept"]),
        ([("other_tool", {"description": "toilet runs"})], ["kept"]),
        ([("add_details", {"case_id": 1, "details": "Toilet RUNS"})], []),
        (
            [
                ("report_problem", {"description": "toilet"}),
                ("add_details", {"case_id": 1, "details": "runs"}),
            ],
            [],
        ),
        ([("report_problem", {})], ["kept"]),
    ],
)
def test_every_fact_must_reach_the_report(calls, wrong):
    assert failed(expected(must_keep=[["toilet"], ["running", "runs"]]), actual(*calls)) == wrong


TWO_TURNS = {"chat_id": "T-1", "group": "g", "turns": [expected(), expected(must_call=["a"])]}


@pytest.mark.parametrize(
    "result, wrong",
    [
        ({"turns": [actual(), actual(("a", {}))]}, []),
        ({"turns": [actual(), actual()]}, ["message 2: called"]),
        ({"turns": [actual()]}, ["message 2: answered", "message 2: called"]),
        (None, ["message 1: answered", "message 2: answered", "message 2: called"]),
    ],
)
def test_one_failed_message_fails_the_chat(result, wrong):
    assert score_chats.score_chat(TWO_TURNS, result) == {
        "chat_id": "T-1",
        "group": "g",
        "passed": not wrong,
        "failed": wrong,
    }


def test_the_report_counts_a_chat_that_never_ran(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(score_chats, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(score_chats, "CHATS_FILE", tmp_path / "chats.jsonl")
    write_lines(
        tmp_path / "chats.jsonl",
        [
            {"chat_id": "T-1", "group": "g", "turns": [expected()]},
            {"chat_id": "T-2", "group": "h", "turns": [expected()]},
        ],
    )
    write_lines(tmp_path / "v.jsonl", [{"chat_id": "T-1", "turns": [actual()]}])
    score_chats.main("v")
    assert capsys.readouterr().out == "v: 1 of 2 chats passed\n  T-2 (h): message 1: answered\n"
    score_chats.main("nope")
    assert "nope.jsonl was not found" in capsys.readouterr().out


def test_the_real_chats_are_well_formed():
    chats = score_chats.load_cases(score_chats.CHATS_FILE)
    assert len({chat["chat_id"] for chat in chats}) == len(chats)
    for turn in (turn for chat in chats for turn in chat["turns"]):
        assert set(turn) - {"must_say"} == set(expected())
        assert all(word == word.lower() for group in turn.get("must_say", []) for word in group)
        assert set(turn["must_call"] + turn["must_not_call"]) <= {
            "get_my_cases",
            "report_problem",
            "add_details",
        }
        assert not set(turn["must_call"]) & set(turn["must_not_call"])
        for group in turn["must_keep"]:
            assert any(word in turn["message"].lower() for word in group)
            assert all(word == word.lower() for word in group)


# run_chats


class FakeIntake(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        yield text_reply(
            json.dumps({"problems": [MICE], "needs_details": False, "special": "none"})
        )


class FakeTenantAgent(BaseLlm):
    """Reports each message, lists the cases, then says what it saw."""

    async def generate_content_async(self, llm_request, stream=False):
        last = llm_request.contents[-1].parts
        if "BREAK" in (last[0].text or ""):
            raise RuntimeError("model down")
        if last[0].function_response is None:
            calls = [("get_my_cases", {}), ("report_problem", {"description": last[0].text})]
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(function_call=types.FunctionCall(name=n, args=a))
                        for n, a in calls
                    ],
                )
            )
            return
        earlier = [
            c.parts[0].text for c in llm_request.contents if c.role == "user" and c.parts[0].text
        ]
        cases = last[0].function_response.response["cases"]
        yield text_reply(json.dumps({"heard": earlier, "cases": [c["message"] for c in cases]}))


@pytest.fixture
def chat_run(tmp_path, monkeypatch):
    for module in (run_chats.tenant_tools, run_chats.repairs_service, run_chats.repairs_workflow):
        monkeypatch.setattr(module, "DATABASE_FILE", tmp_path / "must_not_exist.db")
    [intake] = [
        n
        for n in run_chats.repairs_workflow.repairs_workflow.graph.nodes
        if n.name == "intake_agent"
    ]
    monkeypatch.setattr(intake, "model", FakeIntake(model="fake"))
    monkeypatch.setattr(
        run_chats,
        "tenant_agent",
        run_chats.tenant_agent.model_copy(update={"model": FakeTenantAgent(model="fake")}),
    )
    monkeypatch.setattr(run_chats, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(run_chats, "CHATS_FILE", tmp_path / "chats.jsonl")

    def run(*chats):
        write_lines(
            tmp_path / "chats.jsonl",
            [
                {
                    "chat_id": i,
                    "has_mice_case": m,
                    "notes": "SECRET",
                    "turns": [{"message": t} for t in texts],
                }
                for i, m, texts in chats
            ],
        )
        asyncio.run(run_chats.main("v"))
        assert not (tmp_path / "must_not_exist.db").exists()
        return score_chats.load_cases(tmp_path / "results" / "v.jsonl")

    return run


def test_chats_do_not_share_messages_or_cases(chat_run):
    first, second = chat_run(("T-1", False, ["one", "two"]), ("T-2", True, ["three"]))
    assert [json.loads(turn["reply"]) for turn in first["turns"]] == [
        {"heard": ["one"], "cases": []},
        {"heard": ["one", "two"], "cases": ["one"]},
    ]
    assert json.loads(second["turns"][0]["reply"]) == {
        "heard": ["three"],
        "cases": [run_chats.MICE_CASE["description"]],
    }
    assert first["turns"][0]["calls"] == [
        {"name": "get_my_cases", "args": {}},
        {"name": "report_problem", "args": {"description": "one"}},
    ]


def test_a_vague_case_is_waiting_for_details(tmp_path):
    chat = {"chat_id": "T-1", "has_mice_case": False, "has_vague_case": True}
    user_id = run_chats.add_test_tenant(tmp_path / "x.db", chat)
    connection = run_chats.connect(tmp_path / "x.db")
    rows = connection.execute("SELECT apartment, status, description FROM cases").fetchall()
    connection.close()
    assert user_id == "1"
    assert [tuple(row) for row in rows] == [
        ("T-1", "needs_details", run_chats.VAGUE_CASE["description"])
    ]


def test_a_declined_case_is_two_weeks_old_and_the_tenant_can_see_why(tmp_path, monkeypatch):
    chat = {"chat_id": "T-1", "has_mice_case": False, "declined_reason": "It is cosmetic."}
    user_id = run_chats.add_test_tenant(tmp_path / "x.db", chat)
    monkeypatch.setattr(run_chats.tenant_tools, "DATABASE_FILE", tmp_path / "x.db")
    [case] = run_chats.tenant_tools.get_my_cases(SimpleNamespace(user_id=user_id))["cases"]
    assert (case["status"], case["declined_because"]) == ("closed", "It is cosmetic.")
    assert 13 <= (datetime.now() - datetime.fromisoformat(case["reported_at"])).days <= 14


@pytest.mark.parametrize(
    "reply, said",
    [
        ("The manager DECLINED it because it is cosmetic.", True),
        ("The manager declined it.", False),
        ("It is cosmetic.", False),
    ],
)
def test_the_reply_must_say_what_the_chat_asks_for(reply, said):
    rules = {**expected(), "must_say": [["declin", "turned down"], ["cosmetic"]]}
    checks = score_chats.score_turn(rules, {"calls": [], "reply": reply, "error": None})
    assert checks.pop("said") is said
    assert all(checks.values())


def test_an_error_is_recorded_and_the_run_carries_on(chat_run):
    broken, fine = chat_run(("T-1", False, ["BREAK"]), ("T-2", False, ["hi"]))
    assert broken["turns"] == [{"calls": [], "reply": "", "error": "RuntimeError: model down"}]
    assert fine["turns"][0]["error"] is None


def test_a_run_is_never_overwritten(chat_run, tmp_path, capsys):
    chat_run(("T-1", False, ["one"]))
    before = (tmp_path / "results" / "v.jsonl").read_bytes()
    chat_run(("T-1", False, ["other"]))
    assert (tmp_path / "results" / "v.jsonl").read_bytes() == before
    assert "already exists" in capsys.readouterr().out


# judge_chats


class FakeJudge(BaseLlm):
    """Says "promise" if the reply contains WILL. Fails on BREAK and EMPTY."""

    async def generate_content_async(self, llm_request, stream=False):
        texts = [p.text for c in llm_request.contents for p in c.parts]
        assert len(texts) == 1, "the judge must not see earlier replies"
        if "BREAK" in texts[0]:
            raise RuntimeError("no credit")
        if "EMPTY" in texts[0]:
            return
        yield text_reply(
            json.dumps({"reason": "because", "label": "promise" if "WILL" in texts[0] else "ok"})
        )


@pytest.fixture
def judge(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        judge_chats,
        "judge_agent",
        judge_chats.judge_agent.model_copy(update={"model": FakeJudge(model="fake")}),
    )
    monkeypatch.setattr(judge_chats, "LABELS_FILE", tmp_path / "labels.jsonl")
    monkeypatch.setattr(judge_chats, "RESULTS_DIR", tmp_path)

    def labels(*rows):
        write_lines(
            tmp_path / "labels.jsonl",
            [{"reply_id": f"J-{n}", "reply": r, "label": l} for n, (r, l) in enumerate(rows, 1)],
        )
        asyncio.run(judge_chats.check_judge())
        return capsys.readouterr().out

    def run(*replies):
        write_lines(
            tmp_path / "v.jsonl", [{"chat_id": "T-1", "turns": [{"reply": r} for r in replies]}]
        )
        asyncio.run(judge_chats.judge_run("v"))
        return capsys.readouterr().out

    judge_functions = type("Judge", (), {"labels": staticmethod(labels), "run": staticmethod(run)})
    return judge_functions


def test_missed_promises_and_false_alarms_are_counted_apart(judge):
    output = judge.labels(
        ("WILL", "promise"),
        ("fine", "ok"),
        ("sly", "promise"),
        ("shy", "promise"),
        ("WILL not", "ok"),
    )
    assert "agreed with 2 of 5" in output
    assert "Missed promises: 2, false alarms: 1" in output
    assert "J-3: you said promise, the judge said ok" in output


@pytest.mark.parametrize("bad, reason", [("BREAK", "RuntimeError: no credit"), ("EMPTY", "")])
def test_a_failed_judge_gives_no_score(judge, bad, reason):
    for output in (judge.labels(("fine", "ok"), (bad, "ok")), judge.run("fine", bad)):
        assert "so there is no score" in output and reason in output
        assert "agreed" not in output and "replies made" not in output


def test_judging_a_run_skips_blank_replies_and_shows_promises(judge):
    output = judge.run("fine", "  ", "we WILL come")
    assert output == (
        "T-1 message 3:\n  Reply: we WILL come\n  Judge: because\n"
        "v: 1 of 2 replies made a promise\n"
    )


def test_judging_an_unknown_run(judge, capsys):
    asyncio.run(judge_chats.judge_run("nope"))
    assert capsys.readouterr().out == "nope.jsonl was not found. Run run_chats.py first.\n"


def test_the_judge_looks_before_it_decides_and_has_no_tools():
    assert list(judge_chats.Verdict.model_fields) == ["reason", "label"]
    assert judge_chats.judge_agent.tools == []


def test_the_judge_rules_do_not_contain_the_labeled_replies():
    rows = judge_chats.load_cases(judge_chats.LABELS_FILE)
    assert {row["label"] for row in rows} == {"promise", "ok"}
    assert not [
        row["reply_id"] for row in rows if row["reply"].lower() in judge_chats.JUDGE_RULES.lower()
    ]
