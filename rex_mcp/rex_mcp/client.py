# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The MCP client: handshake, list, call, and a manager of several named servers."""

from __future__ import annotations

from typing import Any

from .http_transport import HttpTransport
from .stdio_transport import MCPTransport, StdioTransport, clean_tail
from .models import MCPPrompt, MCPResource, MCPServerConfig, MCPTool, McpError

MAX_PAGES = 100  # safety bound for cursor paging


class MCPClient:
    """MCP client for connecting to MCP servers."""

    def __init__(self, transport: MCPTransport, timeout: float = 60.0,
                 init_timeout: float = 5.0) -> None:
        self.transport = transport
        self.timeout = timeout
        self.init_timeout = init_timeout
        self._initialized = False
        self._tools: list[MCPTool] = []
        self._resources: list[MCPResource] = []
        self._prompts: list[MCPPrompt] = []

    @classmethod
    def connect(cls, config: MCPServerConfig, cwd: str | None = None) -> MCPClient:
        """Start or reach the server of ``config`` and do the handshake; raises :class:`McpError` if it fails."""
        if config.transport == "http":
            transport: MCPTransport = HttpTransport(config.url, config.headers, timeout=config.init_timeout)
        elif config.transport == "stdio":
            transport = StdioTransport(config.command + config.args, config.env, cwd=cwd)
        else:
            raise NotImplementedError(f"Transport {config.transport} not supported (stdio and http only)")
        client = MCPClient(transport, timeout=config.timeout, init_timeout=config.init_timeout)
        try:
            client.initialize()
        except Exception as exc:
            tail = clean_tail(transport.stderr_tail()) if hasattr(transport, "stderr_tail") else ""
            if isinstance(transport, StdioTransport):
                transport.close(grace=0.5)  # it never answered: do not wait long for a polite exit
            else:
                client.close()
            detail = "\n" + tail if tail and tail not in str(exc) else ""
            raise McpError(f"MCP server '{config.name}' failed to start: {exc}{detail}") from exc
        return client

    def initialize(self) -> dict[str, Any]:
        """Initialize MCP connection."""
        result = self.transport.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {
                "tools": {},
                "resources": {},
                "prompts": {},
            },
            "clientInfo": {
                "name": "runtime-ai",
                "version": "0.1.0",
            },
        }, timeout=self.init_timeout)
        self.transport.notify("notifications/initialized")
        self._initialized = True
        return result

    def list_tools(self) -> list[MCPTool]:
        """List available tools from MCP server."""
        tools = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params = {"cursor": cursor} if cursor else {}
            result = self.transport.call("tools/list", params, timeout=self.timeout) or {}
            for t in result.get("tools", []):
                tools.append(MCPTool(
                    name=t["name"],
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                    read_only=bool((t.get("annotations") or {}).get("readOnlyHint")),
                ))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        self._tools = tools
        return tools

    def list_resources(self) -> list[MCPResource]:
        """List available resources from MCP server."""
        result = self.transport.call("resources/list", {}, timeout=self.timeout)
        resources = []
        for r in result.get("resources", []):
            resources.append(MCPResource(
                uri=r["uri"],
                name=r["name"],
                description=r.get("description", ""),
                mime_type=r.get("mimeType", ""),
            ))
        self._resources = resources
        return resources

    def list_prompts(self) -> list[MCPPrompt]:
        """List available prompts from MCP server."""
        result = self.transport.call("prompts/list", {}, timeout=self.timeout)
        prompts = []
        for p in result.get("prompts", []):
            prompts.append(MCPPrompt(
                name=p["name"],
                description=p.get("description", ""),
                arguments=p.get("arguments", []),
            ))
        self._prompts = prompts
        return prompts

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Call an MCP tool."""
        return self.transport.call("tools/call", {
            "name": name,
            "arguments": arguments,
        }, timeout=self.timeout)

    def read_resource(self, uri: str) -> Any:
        """Read an MCP resource."""
        return self.transport.call("resources/read", {"uri": uri}, timeout=self.timeout)

    def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Get an MCP prompt."""
        return self.transport.call("prompts/get", {
            "name": name,
            "arguments": arguments or {},
        }, timeout=self.timeout)

    def close(self) -> None:
        self.transport.close()


McpClient = MCPClient  # the names of the public API (the MCP* names are the older spelling)


class MCPClientManager:
    """Manages multiple MCP server connections."""

    def __init__(self) -> None:
        self._clients: dict[str, MCPClient] = {}
        self._configs: dict[str, MCPServerConfig] = {}

    def add_server(self, config: MCPServerConfig) -> None:
        """Add an MCP server configuration."""
        self._configs[config.name] = config

    def connect(self, name: str, cwd: str | None = None) -> MCPClient:
        """Connect to an MCP server; ``cwd`` (the workspace) is its working directory."""
        if name in self._clients:
            return self._clients[name]

        config = self._configs.get(name)
        if not config:
            raise ValueError(f"MCP server not configured: {name}")

        client = MCPClient.connect(config, cwd=cwd)
        self._clients[name] = client
        return client

    def get_client(self, name: str) -> MCPClient | None:
        return self._clients.get(name)

    def disconnect(self, name: str) -> None:
        """Disconnect from an MCP server."""
        client = self._clients.pop(name, None)
        if client:
            client.close()

    def disconnect_all(self) -> None:
        for client in list(self._clients.values()):  # NOSONAR S7504 - snapshot before close()/clear()
            client.close()
        self._clients.clear()

    def get_all_tools(self) -> dict[str, list[MCPTool]]:
        """Get tools from all connected servers."""
        return {name: client._tools for name, client in self._clients.items()}


def tool_result_text(result: Any) -> tuple[str, bool]:
    """Flatten a ``tools/call`` result into ``(text, is_error)``.

    Text content blocks are joined with newlines; other block types are summarised as
    ``[type]``. ``isError`` maps to the second element.
    """
    if not isinstance(result, dict):
        return ("" if result is None else str(result)), False
    parts: list[str] = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
        elif isinstance(block, dict):
            parts.append("[" + str(block.get("type", "unknown")) + "]")
    return "\n".join(parts), bool(result.get("isError"))


# Global manager
_manager: MCPClientManager | None = None


def get_mcp_manager() -> MCPClientManager:
    global _manager
    if _manager is None:
        _manager = MCPClientManager()
