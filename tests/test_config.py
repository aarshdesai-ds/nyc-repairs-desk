"""config.yaml holds the model settings and the working limits; the code reads them from there."""

from datetime import date

from repairs_desk.agents import intake_agent, manager_agent, tenant_agent
from repairs_desk.api import login_api, message_limit
from repairs_desk.auth import auth
from repairs_desk.deadlines import daily_check, deadline_checks
from repairs_desk.utils.config import CONFIG_PATH, config, load_config


def test_config_file_is_at_the_project_root():
    assert CONFIG_PATH.name == "config.yaml"
    assert (CONFIG_PATH.parent / "pyproject.toml").exists()
    assert load_config() == config


def test_values_are_the_ones_the_code_used_before():
    assert config["llm"] == {
        "model": "gemini-3.8-flash",
        "temperature": 0,
        "max_output_tokens": 2000,
    }
    assert config["judge"] == {
        "model": "gemini-3.8-flash",
        "temperature": 0,
        "max_output_tokens": 2000,
    }
    assert config["manager_tools"] == {"timeout_seconds": 30}
    assert config["limits"] == {
        "chat_messages": 30,
        "chat_window_seconds": 3600,
        "login_attempts": 5,
        "login_window_seconds": 900,
        "session_hours": 12,
    }
    assert config["deadlines"] == {"remind_days": 3, "check_seconds": 3600}


def test_every_agent_uses_the_llm_settings():
    for agent in [
        intake_agent.intake_agent,
        tenant_agent.tenant_agent,
        manager_agent.manager_agent,
    ]:
        assert agent.model == config["llm"]["model"]
        assert agent.generate_content_config.temperature == config["llm"]["temperature"]
        assert agent.generate_content_config.max_output_tokens == config["llm"]["max_output_tokens"]
    assert (
        manager_agent.manager_tools._connection_params.timeout
        == config["manager_tools"]["timeout_seconds"]
    )


def test_the_limits_come_from_the_config():
    limits = config["limits"]
    assert (message_limit.MAX_MESSAGES, message_limit.WINDOW_SECONDS) == (
        limits["chat_messages"],
        limits["chat_window_seconds"],
    )
    assert (login_api.MAX_ATTEMPTS, login_api.WINDOW_SECONDS) == (
        limits["login_attempts"],
        limits["login_window_seconds"],
    )
    assert auth.SESSION_HOURS == limits["session_hours"]
    assert deadline_checks.REMIND_DAYS == config["deadlines"]["remind_days"]
    assert daily_check.CHECK_SECONDS == config["deadlines"]["check_seconds"]
    assert daily_check.BUILDING_ID == config["city_notices"]["building_id"]
    assert daily_check.NOTICES_SINCE == config["city_notices"]["since"]


def test_the_city_notice_settings_have_the_right_types():
    # Without quotes YAML reads a building ID as a number, and the city is never asked.
    assert isinstance(config["city_notices"]["building_id"], str)
    assert isinstance(config["city_notices"]["since"], date)
