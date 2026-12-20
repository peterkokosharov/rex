# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""What goes wrong and how it shows: a server that cannot start, a tool that reports an error, a bad file."""

import sys
import tempfile
from pathlib import Path

import _path  # noqa: F401
from rex_mcp import McpClient, McpConfigError, McpError, McpServerConfig, load_servers, tool_result_text

SERVER = str(Path(__file__).with_name("echo_server.py"))


def main() -> None:
    try:  # 1. the command does not exist: an error at once, never a hang
        McpClient.connect(McpServerConfig(name="ghost", command=["no-such-program-xyz"]))
    except (McpError, OSError) as exc:
        print("cannot start:", type(exc).__name__)

    client = McpClient.connect(McpServerConfig(name="demo", command=[sys.executable, SERVER]))
    try:  # 2. a tool that fails is not an exception: the result carries is_error
        text, is_error = tool_result_text(client.call_tool("fail", {}))
        print("fail ->", text, "| is_error =", is_error)
    finally:
        client.close()

    with tempfile.TemporaryDirectory() as folder:  # 3. a file that is not a server list
        bad = Path(folder) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        try:
            load_servers([bad])
        except McpConfigError as exc:
            print("bad file:", isinstance(exc, McpError))


if __name__ == "__main__":
    main()
