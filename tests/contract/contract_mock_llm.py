# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""A scripted OpenAI-compatible chat endpoint on 127.0.0.1 for the contract transcripts (stdlib, no network).

Each POST pops one reply from the script. A reply is a dict: ``{"text": "..."}`` (streamed answer),
``{"tool": "bash", "args": {...}}`` (one tool call), or ``{"hang": "partial text"}`` (stream the text, then keep
the connection open with comment lines until the client closes it: for stop/cancel scenarios).
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HANG_SECONDS = 20.0


def _chunks(reply: dict) -> list[dict]:
    call = None
    if "tool" in reply:
        call = {"index": 0, "id": "call_1", "type": "function",
                "function": {"name": reply["tool"], "arguments": json.dumps(reply["args"])}}
    text = reply.get("text") or reply.get("hang") or ""
    delta: dict = {"content": text} if text else {}
    if call:
        delta["tool_calls"] = [call]
    finish = "tool_calls" if call else "stop"
    return [{"choices": [{"index": 0, "delta": delta}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]


class MockLLM:
    """Start with a script; ``url`` is the base URL (ends in /v1); ``requests`` keeps every POST body."""

    def __init__(self, script: list[dict]) -> None:
        self.script, self.requests = list(script), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802 - http.server API (model list)
                data = json.dumps({"data": [{"id": "fake-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # noqa: N802 - http.server API
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                reply = outer.script.pop(0) if outer.script else {"text": "(script exhausted)"}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    self._stream(reply)
                except OSError:
                    pass  # the client closed the stream (stop / cancel)

            def _stream(self, reply):
                first, last = _chunks(reply)
                self.wfile.write(f"data: {json.dumps(first)}\n\n".encode())
                self.wfile.flush()
                if "hang" in reply:
                    deadline = time.monotonic() + HANG_SECONDS
                    while time.monotonic() < deadline:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        time.sleep(0.05)
                    return
                self.wfile.write(f"data: {json.dumps(last)}\n\ndata: [DONE]\n\n".encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
