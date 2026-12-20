# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Plain data the client hands out: server settings, tools, resources, prompts, and the error base."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class McpError(RuntimeError):
    """A server or its configuration failed (start, protocol, timeout of the server, bad config file)."""


@dataclass
class MCPServerConfig:
    """MCP server configuration."""
    name: str
    command: list[str]
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    transport: str = "stdio"  # "stdio" or "http"
    url: str = ""  # http transport only
    timeout: float = 60.0  # per-request timeout in seconds
    headers: dict[str, str] = field(default_factory=dict)  # HTTP transport only
    init_timeout: float = 5.0  # initialize handshake timeout in seconds


McpServerConfig = MCPServerConfig  # the name of the public API (MCPServerConfig is the older spelling)


@dataclass
class MCPTool:
    """MCP tool definition."""
    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool = False  # annotations.readOnlyHint, as the server claims it


@dataclass
class MCPResource:
    """MCP resource definition."""
    uri: str
    name: str
    description: str = ""
    mime_type: str = ""


@dataclass
class MCPPrompt:
    """MCP prompt template."""
    name: str
    description: str
    arguments: list[dict[str, Any]] = field(default_factory=list)
