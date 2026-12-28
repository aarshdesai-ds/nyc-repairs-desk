"""Tests for manager_agent.py. The real server is started, but only to list
its tools. No model is used."""

import asyncio

from repairs_desk.agents import manager_agent
from repairs_desk.agents import manager_server


def test_the_agent_gets_every_tool_the_server_has():
    """A wrong name in tool_filter hides a tool without any error."""
    async def names():
        try:
            return {tool.name for tool in await manager_agent.manager_tools.get_tools()}
        finally:
            await manager_agent.manager_tools.close()

    server_tools = {tool.name for tool in asyncio.run(manager_server.mcp.list_tools())}
    assert asyncio.run(names()) == server_tools
    assert not [name for name in server_tools if "approve" in name or "decline" in name]
