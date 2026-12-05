# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Usage-logging proxy in front of kiko, one per run, running on the HOST (outside the container's sight).

It forwards every request unchanged to kiko (with a Host header kiko accepts), streams the response back, and
reads the `usage` block of each response: plain JSON or an SSE stream, OpenAI and Anthropic format (streamed
counters are cumulative, so the maximum of each counter is kept). Rows carry labels set by the harness.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade",
       "content-length", "host"}
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
              "prompt_tokens", "completion_tokens", "cached_tokens")
NUM = re.compile(rb'"(%s)"\s*:\s*(\d+)' % b"|".join(k.encode() for k in USAGE_KEYS))


def usage_of(body: bytes) -> dict:
    """Max value of each usage counter seen in the body."""
    seen: dict = {}
    for key, value in NUM.findall(body):
        name = key.decode()
        seen[name] = max(seen.get(name, 0), int(value))
    return seen


def model_of(body: bytes) -> str:
    try:
        return str(json.loads(body or b"{}").get("model", ""))
    except (ValueError, AttributeError):
        return ""


class UsageProxy(ThreadingHTTPServer):
    """Rows of {t, secs, path, status, model, usage, proxy_error} plus the labels set by the harness."""
    daemon_threads = True

    def __init__(self, kiko_url: str, bind: str = "127.0.0.1", port: int = 0):
        super().__init__((bind, port), _Handler)
        parts = urlsplit(kiko_url)
        self.tls = parts.scheme == "https"
        self.upstream = parts.netloc
        self.rows: list[dict] = []
        self.labels: dict = {}
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def start(self) -> "UsageProxy":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()

    def add(self, row: dict) -> None:
        with self.lock:
            self.rows.append({**self.labels, **row})

    def drain(self) -> list[dict]:
        with self.lock:
            rows, self.rows = self.rows, []
        return rows


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: UsageProxy

    def log_message(self, fmt, *args):  # quiet
        pass

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            parts = []
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    break
                parts.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(parts)
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _upstream_failed(self, exc: OSError, started: float, body: bytes) -> None:
        msg = json.dumps({"error": {"type": "api_error", "message": f"upstream unreachable: {exc}"}}).encode()
        self.send_response(502)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(msg)))
        self.end_headers()
        self.wfile.write(msg)
        self.server.add({"t": round(started, 3), "secs": round(time.time() - started, 2), "path": self.path,
                         "status": 502, "model": model_of(body), "usage": {}, "proxy_error": str(exc)})

    def _stream_back(self, resp) -> tuple[bytes, str | None]:
        tail = bytearray()
        broken = None
        try:
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                tail += chunk
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except OSError as exc:  # client went away (call timeout) or upstream broke mid-stream
            broken = str(exc)
        return bytes(tail), broken

    def _relay(self):
        started = time.time()
        body = self._read_body()
        srv = self.server
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["Host"] = srv.upstream
        if body or self.command in ("POST", "PUT", "PATCH"):
            headers["Content-Length"] = str(len(body))
        conn = (http.client.HTTPSConnection if srv.tls else http.client.HTTPConnection)(srv.upstream, timeout=3600)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except OSError as exc:
            self._upstream_failed(exc, started, body)
            return
        self.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        tail, broken = self._stream_back(resp)
        conn.close()
        if self.command == "POST":
            row = {"t": round(started, 3), "secs": round(time.time() - started, 2), "path": self.path,
                   "status": resp.status, "model": model_of(body), "usage": usage_of(tail)}
            if broken:
                row["stream_error"] = broken
            if resp.status >= 400:
                row["error_body"] = tail[:500].decode("utf-8", "replace")
            srv.add(row)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _relay
