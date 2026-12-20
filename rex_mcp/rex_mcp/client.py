# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The MCP client: handshake, list, call, and a manager of several named servers."""

from __future__ import annotations

from typing import Any

from .http_transport import HttpTransport
from .stdio_transport import MAX_ERROR_MESSAGE, MAX_STDERR_TAIL, McpTransport, StdioTransport, clean_tail
from .models import McpError, McpServerConfig, McpTool, __version__

MAX_PAGES = 100  # safety bound for cursor paging


class McpClient:
    """MCP client for connecting to MCP servers."""

    def __init__(self, transport: McpTransport, timeout: float = 60.0,
                 init_timeout: float = 5.0) -> None:
        self.transport = transport
        self.timeout = timeout
        self.init_timeout = init_timeout
        self._initialized = False
        self._tools: list[McpTool] = []

    @classmethod
    def connect(cls, config: McpServerConfig, cwd: str | None = None) -> McpClient:
        """Start or reach the server of ``config`` and do the handshake; raises :class:`McpError` if it fails."""
        if config.transport == "http":
            transport: McpTransport = HttpTransport(config.url, config.headers, timeout=config.init_timeout)
        elif config.transport == "stdio":
            transport = StdioTransport(config.command + config.args, config.env, cwd=cwd)
        else:
            raise NotImplementedError(f"Transport {config.transport} not supported (stdio and http only)")
        client = cls(transport, timeout=config.timeout, init_timeout=config.init_timeout)
        try:
            client.initialize()
        except Exception as exc:
            tail = clean_tail(transport.stderr_tail()) if hasattr(transport, "stderr_tail") else ""
            if isinstance(transport, StdioTransport):
                transport.close(grace=0.5)  # it never answered: do not wait long for a polite exit
            else:
                client.close()
            reason = clean_tail(str(exc), MAX_STDERR_TAIL + MAX_ERROR_MESSAGE)
            detail = "\n" + tail if tail and tail not in reason else ""
            raise McpError(f"MCP server '{config.name}' failed to start: {reason}{detail}") from exc
        return client

    def initialize(self) -> dict[str, Any]:
        """Initialize MCP connection."""
        result = self.transport.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "clientInfo": {"name": "rex-mcp", "version": __version__},
        }, timeout=self.init_timeout)
        self.transport.notify("notifications/initialized")
        self._initialized = True
        return result

    def list_tools(self) -> list[McpTool]:
        """List available tools from MCP server."""
        tools = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params = {"cursor": cursor} if cursor else {}
            result = self.transport.call("tools/list", params, timeout=self.timeout) or {}
            if not isinstance(result, dict) or not isinstance(result.get("tools", []), list):
                raise McpError("MCP server sent a malformed tools/list result")
            for t in result.get("tools", []):
                if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not t["name"]:
                    continue  # a broken entry is skipped, the good tools stay usable
                annotations = t.get("annotations")
                tools.append(McpTool(
                    name=t["name"],
                    description=str(t.get("description") or ""),
                    input_schema=t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
                    read_only=bool(annotations.get("readOnlyHint")) if isinstance(annotations, dict) else False,
                ))
            cursor = result.get("nextCursor")
            if not cursor or not isinstance(cursor, str):
                break
        self._tools = tools
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Call an MCP tool."""
        return self.transport.call("tools/call", {
            "name": name,
            "arguments": arguments,
        }, timeout=self.timeout)

    def close(self) -> None:
        self.transport.close()


class McpClientManager:
    """Manages multiple MCP server connections."""

    def __init__(self) -> None:
        self._clients: dict[str, McpClient] = {}
        self._configs: dict[str, McpServerConfig] = {}

    def add_server(self, config: McpServerConfig) -> None:
        """Add an MCP server configuration."""
        self._configs[config.name] = config

    def connect(self, name: str, cwd: str | None = None) -> McpClient:
        """Connect to an MCP server; ``cwd`` (the workspace) is its working directory."""
        if name in self._clients:
            return self._clients[name]

        config = self._configs.get(name)
        if not config:
            raise ValueError(f"MCP server not configured: {name}")

        client = McpClient.connect(config, cwd=cwd)
        self._clients[name] = client
        return client

    def get_client(self, name: str) -> McpClient | None:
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

    def get_all_tools(self) -> dict[str, list[McpTool]]:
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

