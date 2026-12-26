# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5, claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""Tools backed by MCP servers (stdio), named ``mcp__<server>__<tool>``.

Servers come from config ``mcp.servers.<name>: {command: [...], env: {...},
enabled: true, timeout: 60, startup_timeout: 5}`` (stdio) or ``{url: "https://...", headers: {...}}`` (streamable
HTTP); the ``ai-rex`` flags ``--mcp-config``, ``--mcp`` and ``--no-mcp`` fill this section.
A server that is disabled or fails to start is
skipped with one line on stderr; the others still load.

The gate classifies every ``mcp__*`` call as kind ``mcp`` (ask unless allowed).
"""

from __future__ import annotations

import re
import sys
from typing import Any

from .base import INTERNAL_ARGS, Tool, ToolSchema
from rex_mcp import McpClient, McpClientManager, tool_result_text, valid_server_name
from rex_mcp.config import server_config
from rex_tools.guard.copyhooks import turn_end

MAX_NAME = 64
MAX_OUTPUT = 100_000  # characters of one MCP result handed to the model
MAX_DESCRIPTION = 2000  # characters of one tool description (it goes into the system prompt)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", part)


def mcp_tool_name(server: str, tool: str) -> str:
    """``mcp__<server>__<tool>`` with ``[A-Za-z0-9_-]`` only, at most 64 characters."""
    prefix = f"mcp__{_safe(server)}__"
    return (prefix + _safe(tool))[:MAX_NAME]


class McpTool(Tool):
    """One tool of one MCP server."""

    def __init__(self, server: str, client: McpClient, name: str, description: str,
                 input_schema: dict[str, Any], read_only: bool = False) -> None:
        self.server = server
        self.read_only = read_only  # the server's own readOnlyHint claim; the loop turns it into an allow rule
        self.remote_name = name
        self._client = client
        params = input_schema if isinstance(input_schema, dict) and input_schema else {}
        if params.get("type") != "object":
            params = {"type": "object", "properties": params.get("properties", {})}
        local = mcp_tool_name(server, name)
        # The description comes from the server and lands in the system prompt: cleaned and bounded.
        desc = _CONTROL.sub("", str(description or ""))
        if len(desc) > MAX_DESCRIPTION:
            desc = desc[:MAX_DESCRIPTION] + " ... (description truncated)"
        text = f"[MCP {server}] {desc}".strip()
        super().__init__(local, text, ToolSchema(local, text, params))

    _synced = False  # before_gate has synced for the coming call: no second sync between the hook and the call

    def before_gate(self) -> None:
        turn_end()
        self._synced = True

    def execute(self, **kwargs: Any) -> Any:
        args = {k: v for k, v in kwargs.items() if k not in INTERNAL_ARGS}
        synced, self._synced = self._synced, False
        if not synced:
            turn_end()  # the server runs on the host: it must see the files the agent wrote in the guard copy
        try:
            text, is_error = tool_result_text(self._client.call_tool(self.remote_name, args))
        finally:
            if not self.read_only:
                turn_end()  # it may have changed files: refresh the guard copy
        # The output comes from a program we did not write: no control or bidi characters, bounded size.
        text = _CONTROL.sub("", text)
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + f"\n... (truncated, {len(text) - MAX_OUTPUT} more characters)"
        if is_error:
            raise RuntimeError(text or "MCP tool reported an error")
        return text


def load_mcp_tools(config: Any, workspace: str | None = None) -> tuple[list[Tool], McpClientManager]:
    """Connect the configured servers (cwd = workspace) and wrap their tools.

    Returns ``(tools, manager)``; the caller disconnects the manager on exit.
    """
    manager = McpClientManager()
    tools: list[Tool] = []
    servers = config.get("mcp.servers", {}) if config is not None else {}
    if not isinstance(servers, dict):
        return tools, manager
    seen: set[str] = set()
    for name, raw in servers.items():
        try:
            if not valid_server_name(_safe(str(name))):
                # mcp__<server>__<tool> must split unambiguously (rules, hooks, UIs): an allow rule
                # mcp__x__* must never reach a server "x_".
                raise ValueError("bad server name (no '__', no '_' at either end)")
            cfg = server_config(str(name), raw)
            if cfg is None:
                continue
            manager.add_server(cfg)
            client = manager.connect(cfg.name, cwd=workspace)
            try:
                listed = client.list_tools()
            except Exception:
                manager.disconnect(cfg.name)
                raise
            for t in listed:
                tool = McpTool(cfg.name, client, t.name, t.description, t.input_schema,
                               bool(getattr(t, "read_only", False)))
                if tool.name in seen:
                    # Sanitising and the 64-char cut can map two tools to one name;
                    # a silent overwrite would let rules approve the wrong tool.
                    print(f"ai-rex: MCP tool '{t.name}' of server '{name}' skipped: "
                          f"duplicate name {tool.name}", file=sys.stderr)
                    continue
                seen.add(tool.name)
                tools.append(tool)
        except Exception as exc:
            first = (str(exc).splitlines() or [type(exc).__name__])[0]
            print(f"ai-rex: MCP server '{name}' skipped: {first}", file=sys.stderr)
    return tools, manager
