"""Integration tests for the tenant tools, agent and chat.

The tools, workflow and temporary database are real. Only the models are
fake, and the real .env file is never loaded.
"""

import asyncio
import json

import dotenv
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from repairs_desk.auth import auth
from repairs_desk.cases import approvals
from repairs_desk.storage import database

_real_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
try:
    from repairs_desk.agents import tenant_tools
    from repairs_desk.cases import repairs_service, repairs_workflow
    from repairs_desk.chat import tenant_chat
finally:
    dotenv.load_dotenv = _real_load_dotenv

PASSWORD = "correct horse battery"
MICE = "UNSANITARY CONDITION | PESTS | MICE"


def model_reply(*parts):
    return LlmResponse(content=types.Content(role="model", parts=list(parts)))


class FakeIntake(BaseLlm):
    """Finds mice, or gas, or nothing yet if it is vague, or breaks."""

    async def generate_content_async(self, llm_request, stream=False):
        text = llm_request.contents[-1].parts[0].text
        answer = {
            "problems": [MICE] if "mice" in text else [],
            "needs_details": "vague" in text and "mice" not in text and "never mind" not in text,
            "special": "danger_not_listed"
            if "gas" in text
            else "not_a_repair"
            if "never mind" in text
            else "none",
        }
        yield model_reply(types.Part(text="{" if "BREAK" in text else json.dumps(answer)))


class FakeChat(BaseLlm):
    """Makes the given tool calls, then gives the final parts."""

    calls: list = []
    final: list = [types.Part(text="done")]

    async def generate_content_async(self, llm_request, stream=False):
        if self.calls and not any(p.function_response for p in llm_request.contents[-1].parts):
            yield model_reply(
                *[
                    types.Part(function_call=types.FunctionCall(name=n, args=a))
                    for n, a in self.calls
                ]
            )
        else:
            yield model_reply(*self.final)


@pytest.fixture(autouse=True)
def database_file(tmp_path, monkeypatch):
    path = tmp_path / "repairs.db"
    for module in (tenant_tools, tenant_chat, repairs_service, repairs_workflow):
        monkeypatch.setattr(module, "DATABASE_FILE", path)
    [intake] = [
        n for n in repairs_workflow.repairs_workflow.graph.nodes if n.name == "intake_agent"
    ]
    monkeypatch.setattr(intake, "model", FakeIntake(model="fake"))
    return path


@pytest.fixture
def connection(database_file):
    conn = database.connect(database_file)
    database.create_tables(conn)
    yield conn
    conn.close()


def add_tenant(connection, email="ana@example.com", apartment="3B"):
    return auth.create_user(connection, email, PASSWORD, "tenant", apartment)["user_id"]


def call_tools(user_id, *calls, apartment="3B"):
    """Run the real tenant agent, with a model that makes these calls."""

    async def run():
        tools = [tenant_tools.get_my_cases, tenant_tools.report_problem, tenant_tools.add_details]
        agent = tenant_chat.tenant_agent.model_copy(
            update={"model": FakeChat(model="fake", calls=list(calls)), "tools": tools}
        )
        runner = InMemoryRunner(agent=agent, app_name="test")
        session = await runner.session_service.create_session(
            app_name="test", user_id=str(user_id), state={"apartment": apartment}
        )
        responses = []
        async for event in runner.run_async(
            user_id=str(user_id),
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text="hi")]),
        ):
            responses += [r.response for r in event.get_function_responses()]
        return responses

    return asyncio.run(run())


def add_case(connection, source_id, apartment="3B", source="tenant"):
    return database.create_case(
        connection,
        {
            "source": source,
            "source_id": source_id,
            "apartment": apartment,
            "description": source_id,
        },
    )["case_id"]


# cases_for_tenant and get_my_cases


def test_a_tenant_sees_only_their_own_cases_newest_first(connection):
    ana = add_tenant(connection)
    bo = add_tenant(connection, "bo@example.com", "4C")
    first, second = add_case(connection, "a"), add_case(connection, "b")
    other = add_case(connection, "c", "4C")
    add_case(connection, "d", source="city")
    add_case(connection, "e", None)
    ids = lambda user: [c["case_id"] for c in database.cases_for_tenant(connection, user)]
    assert (ids(ana), ids(bo), ids(99)) == ([second, first], [other], [])


def test_a_manager_has_no_cases_of_their_own(connection):
    boss = auth.create_user(connection, "boss@example.com", PASSWORD, "manager")["user_id"]
    add_case(connection, "a", None)
    assert database.cases_for_tenant(connection, boss) == []


def test_a_new_tenant_cannot_see_the_last_ones_cases(connection, monkeypatch):
    monkeypatch.setattr(database, "utc_now", lambda: "2026-01-01T00:00:00+00:00")
    add_case(connection, "old")
    assert database.cases_for_tenant(connection, add_tenant(connection)) == []


def test_get_my_cases_gives_the_agent_only_what_it_needs(connection):
    user = add_tenant(connection)
    case_id = add_case(connection, "Mice!")
    [response] = call_tools(user, ("get_my_cases", {}))
    [case] = response["cases"]
    assert set(case) == {
        "case_id",
        "problem",
        "message",
        "status",
        "reported_at",
        "declined_because",
    }
    assert (case["case_id"], case["problem"], case["message"], case["status"]) == (
        case_id,
        None,
        "Mice!",
        "new",
    )


def test_a_tenant_sees_why_a_case_was_declined_and_nothing_internal(connection, monkeypatch):
    user = add_tenant(connection)
    monkeypatch.setattr(database, "utc_now", lambda: "2099-01-16T03:08:33+00:00")
    declined, finished = add_case(connection, "mice"), add_case(connection, "tap")
    for case_id in (declined, finished):
        database.change_status(connection, case_id, "awaiting_approval", "secret note")
    approvals.decline_case(connection, declined, 7, "same as case 1: mice")
    database.change_status(connection, finished, "closed", "secret note")
    [response] = call_tools(user, ("get_my_cases", {}))
    assert [(c["case_id"], c["status"], c["declined_because"]) for c in response["cases"]] == [
        (finished, "closed", ""),
        (declined, "closed", "same as case 1: mice"),
    ]
    assert {c["reported_at"] for c in response["cases"]} == {"2099-01-15 22:08"}
    assert "secret" not in str(response) and "manager 7" not in str(response)


@pytest.mark.parametrize(
    "tool, inputs",
    [
        (tenant_tools.get_my_cases, set()),
        (tenant_tools.report_problem, {"description"}),
        (tenant_tools.add_details, {"case_id", "details"}),
    ],
)
def test_the_model_cannot_choose_who_it_acts_for(tool, inputs):
    assert set(tool.__annotations__) - {"tool_context", "return"} == inputs
    assert tool.__doc__, "the model needs the docstring to know when to use the tool"


def test_the_agent_can_only_look_up_report_and_add_details():
    """It must never get a tool that approves or closes a case."""
    assert [t.__name__ for t in tenant_chat.tenant_agent.tools] == [
        "get_my_cases",
        "report_problem",
        "add_details",
    ]


# report_problem


def test_a_report_becomes_a_case_for_the_signed_in_apartment(connection):
    user = add_tenant(connection)
    [response] = call_tools(user, ("report_problem", {"description": "  mice in apartment 4C  "}))
    [case] = database.cases_for_tenant(connection, user)
    assert response == {
        "status": "success",
        "reply": f"Case {case['case_id']}: The manager will review it.",
    }
    assert (case["apartment"], case["description"], case["problem_code"]) == (
        "3B",
        "mice in apartment 4C",
        "MICE",
    )


def test_two_reports_at_once_are_both_kept(connection):
    user = add_tenant(connection)
    responses = call_tools(
        user,
        ("report_problem", {"description": "mice"}),
        ("report_problem", {"description": "smells of gas"}),
    )
    assert len(database.cases_for_tenant(connection, user)) == 2
    assert "Call 911 once you are outside." in responses[1]["reply"]


def test_a_blank_report_creates_nothing(connection):
    user = add_tenant(connection)
    [response] = call_tools(user, ("report_problem", {"description": "  \n "}))
    assert response["status"] == "invalid"
    assert database.cases_for_tenant(connection, user) == []


def test_a_report_the_intake_agent_cannot_read_is_kept(connection):
    user = add_tenant(connection)
    [response] = call_tools(user, ("report_problem", {"description": "BREAK"}))
    assert "911" in response["reply"]
    assert database.cases_for_tenant(connection, user)[0]["status"] == "needs_review"


# add_note and add_details


def notes(connection):
    return [
        tuple(row)
        for row in connection.execute("SELECT case_id, user_id, text FROM notes ORDER BY note_id")
    ]


def add_case_with_status(connection, source_id, *statuses, apartment="3B"):
    case_id = add_case(connection, source_id, apartment)
    for status in statuses:
        assert database.change_status(connection, case_id, status, "test")["status"] == "success"
    return case_id


def details(user_id, case_id, text):
    [response] = call_tools(user_id, ("add_details", {"case_id": case_id, "details": text}))
    return response


def test_add_note_refuses_unknown_and_closed_cases(connection):
    user = add_tenant(connection)
    closed = add_case_with_status(connection, "a", "closed")
    assert database.add_note(connection, 99, user, "x") == {"status": "not_found"}
    assert database.add_note(connection, closed, user, "x") == {"status": "closed"}
    assert notes(connection) == []


def test_get_notes_says_who_wrote_each_one_but_not_their_email(connection):
    user = add_tenant(connection)
    boss = auth.create_user(connection, "boss@example.com", PASSWORD, "manager")["user_id"]
    first, second = add_case(connection, "a"), add_case(connection, "b")
    for case_id, writer, text in [
        (first, user, "one"),
        (second, user, "other"),
        (first, boss, "two"),
    ]:
        database.add_note(connection, case_id, writer, text)
    notes = database.get_notes(connection, first)
    assert [(note["text"], note["written_by"]) for note in notes] == [
        ("one", "tenant"),
        ("two", "manager"),
    ]
    assert set(notes[0]) == {"note_id", "text", "created_at", "written_by"}
    assert database.get_notes(connection, 99) == []


def test_details_on_a_case_in_progress_become_a_note(connection):
    user = add_tenant(connection)
    case_id = add_case_with_status(connection, "a", "awaiting_approval")
    add_case(connection, "a newer case")
    before = database.get_case(connection, case_id)
    assert details(user, case_id, "  two of them now ") == {
        "status": "success",
        "reply": f"I've added that to case {case_id}.",
    }
    assert notes(connection) == [(case_id, user, "two of them now")]
    assert database.get_case(connection, case_id) == before
    assert len(database.cases_for_tenant(connection, user)) == 2


def test_details_complete_a_vague_case(connection):
    user = add_tenant(connection)
    old = add_case_with_status(connection, "a vague message", "needs_details")
    add_case(connection, "a newer case")
    response = details(user, old, " it is mice ")
    new = database.cases_for_tenant(connection, user)[0]
    assert response == {
        "status": "success",
        "reply": f"Case {new['case_id']}: The manager will review it.",
    }
    assert new["description"] == "a vague message\nit is mice"
    assert (new["apartment"], new["problem_code"], new["status"]) == (
        "3B",
        "MICE",
        "awaiting_approval",
    )
    assert database.get_case(connection, old)["status"] == "closed"
    assert f"case {new['case_id']}" in database.get_history(connection, old)[-1]["reason"]
    assert notes(connection) == []


def test_danger_in_the_details_of_a_vague_case_is_found(connection):
    user = add_tenant(connection)
    old = add_case_with_status(connection, "a vague message", "needs_details")
    assert "Call 911 once you are outside." in details(user, old, "it smells of gas")["reply"]


def test_details_are_kept_when_no_repair_is_found(connection):
    user = add_tenant(connection)
    old = add_case_with_status(connection, "a vague message", "needs_details")
    assert details(user, old, "never mind")["status"] == "success"
    assert notes(connection) == [(old, user, "never mind")]
    assert database.get_case(connection, old)["status"] == "needs_details"


@pytest.mark.parametrize(
    "statuses", [["closed"], ["needs_review", "approved", "scheduled", "fixed"]]
)
def test_a_finished_case_takes_no_details(connection, statuses):
    user = add_tenant(connection)
    case_id = add_case_with_status(connection, "a", *statuses)
    assert details(user, case_id, "it is back")["status"] == "finished"
    assert notes(connection) == []


def test_someone_elses_case_looks_like_no_case_at_all(connection):
    user = add_tenant(connection)
    add_tenant(connection, "bo@example.com", "4C")
    theirs = add_case_with_status(connection, "a vague message", "needs_details", apartment="4C")
    assert details(user, theirs, "mice") == details(user, 99, "mice")
    assert database.get_case(connection, theirs)["status"] == "needs_details"
    assert notes(connection) == []


def test_blank_details_are_refused(connection):
    user = add_tenant(connection)
    case_id = add_case(connection, "a")
    assert details(user, case_id, " \n ")["status"] == "invalid"
    assert notes(connection) == []


# the chat


def chat(monkeypatch, lines, final=None, email="ana@example.com", password=PASSWORD, calls=()):
    model = FakeChat(model="fake", calls=list(calls), final=final or [types.Part(text="Hello Ana")])
    monkeypatch.setattr(
        tenant_chat, "tenant_agent", tenant_chat.tenant_agent.model_copy(update={"model": model})
    )
    typed = iter([email, *lines])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    monkeypatch.setattr(tenant_chat.getpass, "getpass", lambda prompt: password)
    asyncio.run(tenant_chat.main())


def test_chat_skips_blank_lines_and_stops_at_quit(connection, monkeypatch, capsys):
    add_tenant(connection)
    chat(monkeypatch, ["", "  ", "hi", " QUIT "])
    assert capsys.readouterr().out.count("Agent: Hello Ana") == 1


def test_chat_acts_for_the_person_who_logged_in(connection, monkeypatch):
    add_tenant(connection, "bo@example.com", "4C")
    ana = add_tenant(connection)
    chat(
        monkeypatch, ["there are mice", "quit"], calls=[("report_problem", {"description": "mice"})]
    )
    [case] = database.cases_for_tenant(connection, ana)
    assert case["apartment"] == "3B"


def test_chat_looks_up_the_cases_of_the_person_who_logged_in(connection, monkeypatch):
    add_tenant(connection, "bo@example.com", "4C")
    ana = add_tenant(connection)
    looked_up = []
    monkeypatch.setattr(
        tenant_tools, "cases_for_tenant", lambda conn, user_id: looked_up.append(user_id) or []
    )
    chat(monkeypatch, ["any news?", "quit"], calls=[("get_my_cases", {})])
    assert looked_up == [ana]


@pytest.mark.parametrize(
    "details", [{"password": "wrong password"}, {"email": "nobody@example.com"}]
)
def test_chat_refuses_a_bad_login(connection, monkeypatch, capsys, details):
    add_tenant(connection)
    chat(monkeypatch, [], **details)
    assert capsys.readouterr().out == "The email or password is wrong.\n"


def test_chat_refuses_a_manager(connection, monkeypatch, capsys):
    auth.create_user(connection, "boss@example.com", PASSWORD, "manager")
    chat(monkeypatch, [], email="boss@example.com")
    assert "for tenants" in capsys.readouterr().out


def test_chat_joins_the_text_and_skips_parts_without_any(connection, monkeypatch, capsys):
    add_tenant(connection)
    picture = types.Part(inline_data=types.Blob(data=b"x", mime_type="image/png"))
    chat(
        monkeypatch,
        ["hi", "quit"],
        final=[types.Part(text="One, "), picture, types.Part(text="two.")],
    )
    assert "Agent: One, two." in capsys.readouterr().out


def test_an_empty_reply_becomes_the_error_text(connection, monkeypatch, capsys):
    add_tenant(connection)
    chat(monkeypatch, ["hi", "quit"], final=[types.Part(text=" ")])
    assert f"Agent: {tenant_chat.ERROR_TEXT}" in capsys.readouterr().out


def test_the_chat_carries_on_after_an_error(connection, monkeypatch, capsys):
    add_tenant(connection)
    answers = iter([RuntimeError("model down"), "Back again"])

    async def flaky(*args):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(tenant_chat, "send_message", flaky)
    chat(monkeypatch, ["hi", "hi", "quit"])
    output = capsys.readouterr().out
    assert f"Agent: {tenant_chat.ERROR_TEXT}\nAgent: Back again" in output
