# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""A scripted HTTP server on 127.0.0.1 for provider tests (no network): ``Answer`` scripts one reply, the
``server`` fixture records each request's path, lower-cased headers and JSON body.

``Answer(lines=[...])`` streams a body: a ``str`` item is sent with a newline after it, a ``bytes`` item is sent
as is (an event split across reads, CRLF line ends), a ``float`` item pauses that many seconds (a stalled server).
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from rexlib.providers.http import StdlibHttp


class Answer:
    def __init__(self, status=200, body=b"", headers=None, lines=None, delay=0.0):
        self.status, self.headers, self.lines, self.delay = status, dict(headers or {}), lines, delay
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")


class Server:
    """ThreadingHTTPServer on 127.0.0.1 answering POSTs from a script; records path, headers and JSON body."""

    def __init__(self):
        self.answers: list[Answer] = []
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                       "body": json.loads(raw)})
                answer = outer.answers.pop(0)
                time.sleep(answer.delay)
                try:
                    self._send(answer)
                except OSError:
                    pass  # the client gave up (timeout tests)

            def _send(self, answer):
                self.send_response(answer.status)
                for key, value in answer.headers.items():
                    self.send_header(key, value)
                if answer.lines is None:
                    self.send_header("Content-Length", str(len(answer.body)))
                    self.end_headers()
                    self.wfile.write(answer.body)
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()  # HTTP/1.0: the body ends when the connection closes
                for line in answer.lines:
                    if isinstance(line, float):
                        time.sleep(line)
                        continue
                    self.wfile.write(line if isinstance(line, bytes) else line.encode("utf-8") + b"\n")
                    self.wfile.flush()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    srv = Server()
    yield srv
    srv.close()


class RecordingHttp:
    """An HTTP backend over ``StdlibHttp`` that remembers every response and whether it was closed; it raises
    ``KeyboardInterrupt`` (Ctrl-C) while reading after ``interrupt_after`` lines."""

    def __init__(self, interrupt_after=None):
        self.inner, self.responses, self.interrupt_after = StdlibHttp(), [], interrupt_after

    def request(self, *args, **kwargs):
        resp = self.inner.request(*args, **kwargs)
        self.responses.append(resp)
        resp.closed = False
        lines, close, limit = resp.iter_lines, resp.close, self.interrupt_after

        def iter_lines():
            for n, line in enumerate(lines()):
                if limit is not None and n >= limit:
                    raise KeyboardInterrupt
                yield line

        def closing():
            resp.closed = True
            close()

        resp.iter_lines, resp.close = iter_lines, closing
        return resp
