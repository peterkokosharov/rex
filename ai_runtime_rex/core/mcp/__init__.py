# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The MCP client moved to the library ``rex_mcp``; this path re-exports it (``cliconfig`` stays: ai-rex flags)."""

from rex_mcp import *  # noqa: F401,F403
from rex_mcp import (HttpTransport, MCPClient, MCPClientManager, MCPPrompt, MCPResource, MCPServerConfig,  # noqa: F401
                     MCPTool, MCPTransport, StdioTransport, clean_tail, get_mcp_manager, tool_result_text)
