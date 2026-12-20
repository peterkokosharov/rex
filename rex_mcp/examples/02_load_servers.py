# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Read a ``mcpServers`` JSON file (the Claude Code format), connect every server in it, call one tool each."""

import json
import sys
import tempfile
from pathlib import Path

import _path  # noqa: F401
from rex_mcp import McpClient, load_servers, tool_result_text

SERVER = str(Path(__file__).with_name("echo_server.py"))


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "mcp.json"
        path.write_text(json.dumps({"mcpServers": {
            "first": {"command": sys.executable, "args": [SERVER]},
            "second": {"command": sys.executable, "args": [SERVER], "timeout": 30},
            "off": {"command": "does-not-exist", "disabled": True},
        }}), encoding="utf-8")
        servers = load_servers([path])
    print("servers:", sorted(servers))  # "off" is left out: it is disabled
    for name, config in servers.items():
        client = McpClient.connect(config)
        try:
            print(name, "->", tool_result_text(client.call_tool("echo", {"text": "hi from " + name}))[0])
        finally:
            client.close()


if __name__ == "__main__":
    main()
