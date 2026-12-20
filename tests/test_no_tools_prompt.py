# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""--no-tools is plain chat: the system prompt must not describe tools or tell the model to call them
(a model told to "call a tool" with none offered answered with tool-call JSON instead of text)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD = ("You have access to the following tools", "Tool use:", "call it", "tool call")


def _loop(tool_names):
    from ai_runtime_rex.core.agent import create_agent_loop
    from ai_runtime_rex.core.config import Config
    cfg = Config({"liteLLM": {"base_url": "http://dummy:4000", "api_key": "dummy", "model": "m"}})
    return create_agent_loop(cfg, tool_names=tool_names)


def test_no_tools_loop_sends_plain_system_prompt():
    from ai_runtime_rex.core.agent.llm_turn import get_llm_response
    loop = _loop([])
    seen = {}

    class Fake:
        def chat_completion(self, messages, tools=None, tool_choice=None, stream=True):
            seen["system"], seen["tools"] = messages[0].content, tools
            return iter([SimpleNamespace(content="OK", tool_calls=None, finish_reason=None, usage=None),
                         SimpleNamespace(content="", tool_calls=None, finish_reason="stop", usage=None)])

    loop.llm = Fake()
    loop.state.messages = []
    from ai_runtime_rex.core.llm import ChatMessage
    loop.state.messages.append(ChatMessage(role="user", content="Answer only: OK"))
    get_llm_response(loop)
    assert seen["tools"] is None
    for bad in BAD:
        assert bad not in seen["system"], bad


def test_oneshot_no_tools_prints_plain_text(tmp_path):
    got = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self):
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for d in ({"choices": [{"index": 0, "delta": {"role": "assistant", "content": "OK"}}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(b"data: " + json.dumps(d).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = subprocess.run([sys.executable, "-m", "runtime", "--base-url", f"http://127.0.0.1:{srv.server_port}",
                            "-m", "haiku", "-i", "Answer only: OK", "--no-tools"], cwd=ROOT, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "OK"
    assert "tools" not in got["body"]
    for bad in BAD:
        assert bad not in got["body"]["messages"][0]["content"], bad
