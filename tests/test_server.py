"""Tests that run the MCP server through a real client connection, in memory.

The other tests call handlers directly, so they can all pass on an SDK version the server cannot start on.
"""

from unittest.mock import AsyncMock

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import TextContent

from newrelic_mcp.config import NewRelicConfig
from newrelic_mcp.handlers.tool_definitions import get_all_tools
from newrelic_mcp.server import NewRelicMCPServer


@pytest.fixture
def server(config) -> NewRelicMCPServer:
    """A configured server whose tool and resource handlers never reach New Relic."""
    server = NewRelicMCPServer(config)
    server.tool_handlers.handle_tool_call = AsyncMock(return_value=[TextContent(type="text", text="handled")])
    return server


async def test_lists_every_defined_tool(server):
    async with Client(server.server) as client:
        result = await client.list_tools()
    assert [tool.name for tool in result.tools] == [tool.name for tool in get_all_tools()]


async def test_lists_resources(server):
    async with Client(server.server) as client:
        result = await client.list_resources()
    assert "newrelic://applications" in [resource.uri for resource in result.resources]


async def test_valid_call_reaches_the_handler(server):
    async with Client(server.server) as client:
        result = await client.call_tool("delete_alert_policy", {"policy_id": "42"})
    assert not result.is_error
    assert result.content[0].text == "handled"
    server.tool_handlers.handle_tool_call.assert_awaited_once_with("delete_alert_policy", {"policy_id": "42"})


async def test_call_without_arguments(server):
    async with Client(server.server) as client:
        await client.call_tool("list_alert_policies")
    server.tool_handlers.handle_tool_call.assert_awaited_once_with("list_alert_policies", {})


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("delete_alert_policy", {}, "'policy_id' is a required property"),
        ("get_deployments", {"hours": "lots"}, "'lots' is not of type 'integer'"),
        ("create_alert_policy", {"name": "x", "incident_preference": "NOPE"}, "'NOPE' is not one of"),
    ],
)
async def test_invalid_arguments_never_reach_the_handler(server, tool, arguments, message):
    async with Client(server.server) as client:
        result = await client.call_tool(tool, arguments)
    assert result.is_error
    assert message in result.content[0].text
    server.tool_handlers.handle_tool_call.assert_not_awaited()


async def test_reads_a_resource(server):
    server.resource_handlers.read_resource = AsyncMock(return_value="# Applications")
    async with Client(server.server) as client:
        result = await client.read_resource("newrelic://applications")
    assert result.contents[0].text == "# Applications"


async def test_unknown_resource_says_why(server):
    async with Client(server.server) as client:
        with pytest.raises(MCPError, match="Unknown resource URI: newrelic://nope"):
            await client.read_resource("newrelic://nope")


async def test_without_credentials_tools_are_listed_but_calls_are_refused():
    async with Client(NewRelicMCPServer(NewRelicConfig()).server) as client:
        assert (await client.list_tools()).tools
        result = await client.call_tool("list_alert_policies", {})
    assert result.is_error
    assert "not configured" in result.content[0].text
