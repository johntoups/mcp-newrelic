"""
New Relic MCP Server

A Model Context Protocol server that provides tools and resources for interacting with New Relic.
Supports querying applications, metrics, incidents, dashboards, and managing alerts.
"""

import logging

from jsonschema import Draft202012Validator
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp.types import (
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    ListResourcesResult,
    ListToolsResult,
    PaginatedRequestParams,
    ReadResourceRequestParams,
    ReadResourceResult,
    TextContent,
    TextResourceContents,
)

from .client import NewRelicClient
from .config import NewRelicConfig
from .handlers import ResourceHandlers
from .handlers.tool_definitions import get_all_tools
from .handlers.tool_handlers import ToolHandlers

logger = logging.getLogger(__name__)

NOT_CONFIGURED = (
    "New Relic client not configured. Provide credentials via config file, command line, or environment variables."
)


def _error_result(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], is_error=True)


class NewRelicMCPServer:
    """New Relic MCP Server implementation"""

    def __init__(self, config: NewRelicConfig | None = None):
        self.server = Server(
            "newrelic-mcp",
            on_list_resources=self.handle_list_resources,
            on_read_resource=self.handle_read_resource,
            on_list_tools=self.handle_list_tools,
            on_call_tool=self.handle_call_tool,
        )
        self._input_validators = {tool.name: Draft202012Validator(tool.input_schema) for tool in get_all_tools()}
        self.config = config or NewRelicConfig.from_env()
        self.client: NewRelicClient | None = None

        if self.config.is_valid():
            self.client = NewRelicClient(self.config)
            logger.info("New Relic client initialized for region: %s", self.config.effective_region)
        else:
            logger.warning("New Relic credentials not provided. Server will run with limited functionality.")

        # Initialize handlers
        if self.client:
            self.resource_handlers = ResourceHandlers(self.client, self.config)
            self.tool_handlers = ToolHandlers(self.client, self.config)

    async def handle_list_resources(
        self, _ctx: ServerRequestContext, _params: PaginatedRequestParams | None
    ) -> ListResourcesResult:
        """List available New Relic resources"""
        return ListResourcesResult(resources=self.resource_handlers.get_resources() if self.client else [])

    async def handle_read_resource(
        self, _ctx: ServerRequestContext, params: ReadResourceRequestParams
    ) -> ReadResourceResult:
        """Read a specific New Relic resource"""
        if not self.client:
            raise MCPError(INVALID_PARAMS, NOT_CONFIGURED)
        try:
            text = await self.resource_handlers.read_resource(params.uri)
        except ValueError as e:
            # SDK v2 reports any other exception as a bare "Internal server error", which hides the reason.
            raise MCPError(INVALID_PARAMS, str(e)) from e
        return ReadResourceResult(contents=[TextResourceContents(uri=params.uri, text=text, mime_type="text/plain")])

    async def handle_list_tools(
        self, _ctx: ServerRequestContext, _params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        """List available New Relic tools"""
        return ListToolsResult(tools=get_all_tools())

    async def handle_call_tool(self, _ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        """Validate a tool call's arguments, then run it"""
        arguments = params.arguments or {}
        validator = self._input_validators.get(params.name)
        # SDK v2 no longer checks arguments against the tool's schema, so do it before anything reaches New Relic.
        error = next(validator.iter_errors(arguments), None) if validator else None
        if error:
            return _error_result(f"Input validation error: {error.message}")
        if not self.client:
            return _error_result(f"Error: {NOT_CONFIGURED}")
        return CallToolResult(content=[*await self.tool_handlers.handle_tool_call(params.name, arguments)])

    async def run(self) -> None:
        """Run the MCP server"""
        try:
            async with stdio_server() as (read_stream, write_stream):
                await self.server.run(read_stream, write_stream, self.server.create_initialization_options())
        finally:
            if self.client:
                await self.client.aclose()
