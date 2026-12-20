# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Start a server, list its tools, call one, close. Prints the tool names and the answer."""

import sys
from pathlib import Path

import _path  # noqa: F401  (checkout: puts rex_mcp and rexlib on sys.path)
from rex_mcp import McpClient, McpServerConfig, tool_result_text

SERVER = str(Path(__file__).with_name("echo_server.py"))


def main() -> None:
    config = McpServerConfig(name="demo", command=[sys.executable, SERVER])
    client = McpClient.connect(config)
    try:
        for tool in client.list_tools():
            print("tool:", tool.name, "-", tool.description)
        text, is_error = tool_result_text(client.call_tool("add", {"a": 2, "b": 3}))
        print("add ->", text, "(error)" if is_error else "(ok)")
    finally:
        client.close()


if __name__ == "__main__":
    main()
