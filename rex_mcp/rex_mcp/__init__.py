# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""rex_mcp: a small MCP (Model Context Protocol) client. Standard library plus ``rexlib`` only.

    from rex_mcp import McpServerConfig, McpClient

    client = McpClient.connect(McpServerConfig(name="demo", command=["python", "server.py"]))
    for tool in client.list_tools():          # plain descriptions: name, description, input_schema
        print(tool.name, tool.description)
    text, is_error = tool_result_text(client.call_tool("echo", {"text": "hi"}))
    client.close()

It does not know any agent's tool class: wrap ``list_tools()`` and ``call_tool()`` yourself.
"""

from __future__ import annotations

from .client import MCPClient, MCPClientManager, McpClient, get_mcp_manager, tool_result_text
from .config import McpConfigError, load_servers, parse_file, valid_server_name
from .http_transport import HttpTransport
from .models import MCPPrompt, MCPResource, MCPServerConfig, MCPTool, McpError, McpServerConfig
from .stdio_transport import MAX_STDERR_TAIL, MCPTransport, StdioTransport, clean_tail

__version__ = "0.1.0"

# The first line is the public API; the rest are the older spellings and the transports rex and its tests use.
__all__ = [
    "McpServerConfig", "McpClient", "McpError", "McpConfigError", "load_servers",
    "MCPTool", "MCPResource", "MCPPrompt", "tool_result_text", "valid_server_name", "__version__",
    "MCPServerConfig", "MCPClient", "MCPClientManager", "MCPTransport", "StdioTransport", "HttpTransport",
    "get_mcp_manager", "clean_tail", "MAX_STDERR_TAIL", "parse_file",
]
