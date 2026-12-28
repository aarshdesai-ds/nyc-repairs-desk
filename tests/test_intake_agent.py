"""Tests for intake_agent.py. They check the setup and never call the model."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from repairs_desk.agents import intake_agent as intake

REAL_PILOT = Path(__file__).resolve().parent.parent / "evals" / "pilot.jsonl"
GOOD = {"problems": [], "needs_details": False, "special": "none"}


@pytest.mark.parametrize("special", ["none", "danger_not_listed", "not_a_repair"])
def test_result_accepts_each_special_value(special):
    assert intake.IntakeResult(**{**GOOD, "special": special}).special == special


@pytest.mark.parametrize("field", ["problems", "needs_details", "special"])
def test_every_result_field_is_required(field):
    with pytest.raises(ValidationError):
        intake.IntakeResult(**{k: v for k, v in GOOD.items() if k != field})


@pytest.mark.parametrize(
    "bad",
    [
        {"special": "fire"},
        {"needs_details": None},
        {"problems": "MICE"},
        {"problems": None},
    ],
)
def test_result_refuses_wrong_values(bad):
    with pytest.raises(ValidationError):
        intake.IntakeResult(**{**GOOD, **bad})


def test_every_result_field_is_described_to_the_model():
    fields = intake.IntakeResult.model_json_schema()["properties"]
    assert all(field.get("description") for field in fields.values())


def test_instruction_is_the_rules_then_one_line_per_label():
    text = intake.build_instruction(["A | B | C", "D | E | F"])
    assert text.startswith(intake.RULES)
    assert text.splitlines()[-2:] == ["- A | B | C", "- D | E | F"]


def test_agent_is_told_every_label_in_the_catalog():
    lines = intake.intake_agent.instruction.splitlines()
    assert [line[2:] for line in lines if " | " in line] == list(intake.CATALOG)


def test_instruction_has_no_curly_brackets():
    """ADK would treat them as placeholders to fill in."""
    assert not set("{}") & set(intake.intake_agent.instruction)


def test_no_pilot_message_is_in_the_instruction():
    """Otherwise the eval would test the agent's memory, not its skill."""
    text = " ".join(intake.intake_agent.instruction.lower().split())
    for line in REAL_PILOT.read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        assert " ".join(case["message"].lower().split()) not in text, case["case_id"]


def test_agent_setup():
    agent = intake.intake_agent
    assert agent.output_schema is intake.IntakeResult
    assert agent.output_key == "intake"
    assert agent.tools == []
    assert agent.generate_content_config.temperature == 0
