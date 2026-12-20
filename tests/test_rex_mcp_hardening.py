# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""rex-mcp release audit fixes: cleaned server error messages, capped lines, malformed tools/list results,
timeout validation; plus the small rexlib fixes of the same audit (kill_tree on a reaped process, textmask names)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import rex_mcp
from rex_mcp import (HttpTransport, McpClient, McpConfigError, McpError, McpServerConfig, StdioTransport,
                     load_servers, stdio_transport)

ROOT = Path(__file__).resolve().parent.parent

# A server that answers initialize normally and then replies to every other request with ``ERROR_MESSAGE``.
ERROR_SERVER = r"""
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        reply = {"result": {"protocolVersion": "2024-11-05"}}
    else:
        reply = {"error": {"code": -1, "message": "bad \x1b[31m\x07" + "x" * 5000 + "TAIL"}}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **reply}) + "\n")
    sys.stdout.flush()
"""


def _client(code: str) -> McpClient:
    return McpClient.connect(McpServerConfig(name="t", command=[sys.executable, "-c", code]))


def test_stdio_error_message_is_cleaned_and_cut():
    client = _client(ERROR_SERVER)
    try:
        with pytest.raises(McpError) as info:
            client.call_tool("x", {})
    finally:
        client.close()
    text = str(info.value)
    assert "\x1b" not in text and "\x07" not in text and text.endswith("TAIL")
    assert len(text) < 600


def test_http_error_message_is_cleaned_and_cut(monkeypatch):
    transport = HttpTransport("http://127.0.0.1:1/")
    bad = {"jsonrpc": "2.0", "id": 1, "error": {"message": "a\x1b[2Jb" + "y" * 5000}}
    monkeypatch.setattr(transport, "_post", lambda message, timeout: [bad])
    with pytest.raises(McpError) as info:
        transport.call("tools/list")
    assert "\x1b" not in str(info.value) and len(str(info.value)) < 600


def test_connect_failure_reason_is_cleaned():
    client_code = ERROR_SERVER.replace('"result": {"protocolVersion": "2024-11-05"}', '"error": {"message": "no\\x1b[0m" + "z" * 5000}')
    with pytest.raises(McpError) as info:
        _client(client_code)
    assert "\x1b" not in str(info.value) and len(str(info.value)) < 1200


def test_stdout_line_over_the_cap_fails_the_transport_cleanly(monkeypatch):
    monkeypatch.setattr(stdio_transport, "MAX_LINE", 2000)
    code = "import sys; sys.stdin.readline(); sys.stdout.write('a' * 100000); sys.stdout.flush(); import time; time.sleep(30)"
    with pytest.raises(McpError) as info:
        _client(code)
    assert "longer than 2000 bytes" in str(info.value)


def test_stderr_line_is_truncated(monkeypatch):
    monkeypatch.setattr(stdio_transport, "MAX_STDERR_LINE", 100)
    code = "import sys; sys.stderr.write('e' * 10000 + '\\nnext\\n'); sys.stderr.flush()"
    transport = StdioTransport([sys.executable, "-c", code])
    try:
        transport._proc.wait(timeout=30)
        transport._stderr_thread.join(timeout=10)
        tail = transport.stderr_tail().split("\n")
        assert tail[0] == "e" * 100 and tail[-1] == "next" and len(tail) == 2
    finally:
        transport.close(grace=0.5)


class FakeTransport(stdio_transport.McpTransport):
    def __init__(self, results):
        self.results = list(results)

    def send(self, message):
        pass

    def notify(self, method, params=None):
        pass

    def call(self, method, params=None, timeout=30.0):
        return self.results.pop(0)

    def close(self):
        pass


@pytest.mark.parametrize("result", [[], "text", 5, {"tools": "nope"}, {"tools": 3}])
def test_malformed_tools_list_result_is_an_mcp_error(result):
    if result == []:  # an empty list is falsy: treated like "no result"
        assert McpClient(FakeTransport([result])).list_tools() == []
        return
    with pytest.raises(McpError):
        McpClient(FakeTransport([result])).list_tools()


def test_broken_tool_entries_are_skipped():
    tools = [None, 5, "x", {}, {"name": 3}, {"name": ""}, {"name": "ok", "description": None, "inputSchema": "no",
                                                           "annotations": "no"},
             {"name": "ro", "annotations": {"readOnlyHint": True}}]
    got = McpClient(FakeTransport([{"tools": tools}])).list_tools()
    assert [(t.name, t.description, t.input_schema, t.read_only) for t in got] == [
        ("ok", "", {}, False), ("ro", "", {}, True)]


@pytest.mark.parametrize("value", [[1], {"a": 1}, -1, 0, "nan", "inf", float("inf"), True, "soon"])
def test_bad_timeouts_are_config_errors(tmp_path, value):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"mcpServers": {"s": {"command": "prog", "timeout": value}}}).replace("Infinity", '"inf"'))
    with pytest.raises(McpConfigError, match="timeout"):
        load_servers([path])
    path.write_text(json.dumps({"mcpServers": {"s": {"command": "prog", "startup_timeout": value}}}))
    with pytest.raises(McpConfigError, match="startup_timeout"):
        load_servers([path])


def test_good_timeouts_and_env_strings(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"mcpServers": {"s": {"command": "prog", "timeout": "2.5", "startup_timeout": 3,
                                                     "env": {"A": 1, "B": True}}}}))
    cfg = load_servers([path])["s"]
    assert (cfg.timeout, cfg.init_timeout, cfg.env) == (2.5, 3.0, {"A": "1", "B": "True"})


def test_installed_rex_mcp_is_used_when_asked():
    if os.environ.get("REX_MCP_TEST_INSTALLED") != "1":
        pytest.skip("only in the rex-mcp wheel CI job")
    assert not Path(rex_mcp.__file__).resolve().is_relative_to(ROOT)


# ---------------------------------------------------------------- rexlib fixes of the same audit

def test_kill_tree_ignores_a_reaped_process(monkeypatch):
    from rexlib import proc

    class Reaped:
        pid = 4242

        def poll(self):
            return 0

        def kill(self):
            raise AssertionError("must not be called")

    def boom(*a, **k):
        raise AssertionError("must not be called")
    monkeypatch.setattr(proc.subprocess, "run", boom)
    if hasattr(proc.os, "killpg"):
        monkeypatch.setattr(proc.os, "killpg", boom)
    proc.kill_tree(Reaped())


def test_kill_tree_still_kills_a_running_process():
    from rexlib import proc
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **proc.popen_group_kwargs())
    proc.kill_tree(p)
    assert p.wait(timeout=20) != 0


def test_textmask_names_and_docs():
    from rexlib import textmask
    assert textmask.maskable("abc") and not textmask.maskable("a;b")
    assert not hasattr(textmask, "clean")
    assert "does NOT strip terminal escapes" in textmask.__doc__
    assert textmask.mask_text("***" + "a" * 21) == "***"  # the documented exception to "unchanged without a secret"


def test_bash_summary_first_line_has_no_raw_control_characters():
    from rexlib.tools.base import default_describe
    summary, _ = default_describe("bash", {"command": "echo a\rb\x1b[2J"})
    assert "\r" not in summary and "\x1b" not in summary and "⟦U+000D⟧" in summary
