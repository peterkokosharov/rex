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

from .client import McpClient, McpClientManager, tool_result_text
from .config import McpConfigError, load_servers, parse_file, valid_server_name
from .http_transport import HttpTransport
from .models import McpError, McpServerConfig, McpTool, __version__
from .stdio_transport import MAX_STDERR_TAIL, McpTransport, StdioTransport, clean_tail

__all__ = [
    "McpServerConfig", "McpClient", "McpClientManager", "McpTool", "McpError", "McpConfigError",
    "load_servers", "parse_file", "tool_result_text", "valid_server_name", "__version__",
    "McpTransport", "StdioTransport", "HttpTransport", "clean_tail", "MAX_STDERR_TAIL",
]
