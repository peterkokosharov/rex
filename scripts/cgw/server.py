# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""The loopback HTTP server: Host and bearer-token checks, request body limits, concurrency slots, the plain and
the tool-mode chat path, JSON or SSE answers, and a log line with counts only."""

from __future__ import annotations

import hmac
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .errors import INVALID_REQUEST, GatewayError
from .process import run_claude, safe_which
from .prompt import ENVELOPE_SCHEMA, SYSTEM_PROMPT_LINE, flatten_messages, render_tool_prompt
from .request import ALIASES, ToolSpec, tool_spec, valid_model
from .responses import completion_body, error_body, openai_tool_calls, openai_usage, sse_events
from .turn import run_tool_turn

HOST = "127.0.0.1"
DEFAULT_PORT = 4000
DEFAULT_MODEL = "haiku"
DEFAULT_TIMEOUT = 300.0
DEFAULT_MAX_CONCURRENT = 4
MAX_BODY = 32 * 1024 * 1024
ERROR_DRAIN_MAX = 4 * 1024 * 1024  # an error answer reads at most this much of an unread body (2 MB tested)
DRAIN_CHUNK = 64 * 1024
_LOCAL_HOSTS = ("127.0.0.1", "localhost")
_CHAT_PATHS = ("/v1/chat/completions", "/chat/completions")
_SERVER_OPTIONS = frozenset({"token", "flags", "max_concurrent", "json_schema"})


def host_allowed(host: str | None, port: int) -> bool:
    """Host header must name this loopback server (DNS-rebinding defence)."""
    if not host:
        return False
    host = host.strip().lower()
    allowed = set(_LOCAL_HOSTS) | {f"{h}:{port}" for h in _LOCAL_HOSTS}
    return host in allowed


def token_ok(header: str | None, token: str | None) -> bool:
    """No token configured: always ok. Otherwise a constant-time Bearer check."""
    if not token:
        return True
    if not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer "):].encode("utf-8"), token.encode("utf-8"))


class _Job:
    """What one chat request has learnt so far, for its answer and its log line."""

    def __init__(self) -> None:
        self.model = ""
        self.spec: ToolSpec | None = None
        self.turn: dict[str, Any] = {}


class GatewayHandler(BaseHTTPRequestHandler):
    server_version = "claude-cli-gateway/1"
    timeout = 30  # seconds a client may stall while sending (also bounds an error drain)
    # The timeout is per socket operation, so a slow client can still hold a thread longer; acceptable because the
    # gateway binds 127.0.0.1 only (local clients).
    # Set on the server instance: default_model, claude_bin, timeout, runner.

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # default access log is replaced by _log (no bodies, no headers)

    def _log(self, model: str, started: float, status: int, extra: str = "") -> None:
        ms = (time.monotonic() - started) * 1000
        tail = f" {extra}" if extra else ""
        sys.stderr.write(f"{self.command} {self.path} model={model or '-'} {ms:.0f}ms status={status}{tail}\n")

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        if status >= 400 and self.command == "POST" and not getattr(self, "_body_read", True):
            self._discard_body()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _discard_body(self) -> None:
        """An error answered before the body was read: read and discard the body (64 KB pieces, at most
        ERROR_DRAIN_MAX) and close afterwards. An unread body makes the close reset the connection on Windows before
        the client reads the answer."""
        self._body_read = True
        self.close_connection = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if not 0 < length <= ERROR_DRAIN_MAX:
            return                    # too big to read for an error: close without reading
        try:
            while length > 0:
                chunk = self.rfile.read(min(length, DRAIN_CHUNK))
                if not chunk:
                    break
                length -= len(chunk)
        except OSError:
            pass

    def _check_request(self, started: float) -> bool:
        """Host and token checks for every request; sends the error itself."""
        if not host_allowed(self.headers.get("Host"), self.server.server_address[1]):
            self._send_json(403, error_body("forbidden host", "forbidden"))
            self._log("", started, 403)
            return False
        if not token_ok(self.headers.get("Authorization"), self.server.token):
            self._send_json(401, error_body("missing or wrong bearer token", "unauthorized"))
            self._log("", started, 401)
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        started = time.monotonic()
        if not self._check_request(started):
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/v1/models", "/models"):
            now = int(time.time())
            models = list(ALIASES)
            if self.server.default_model not in models:
                models.append(self.server.default_model)
            body = {"object": "list", "data": [
                {"id": m, "object": "model", "created": now, "owned_by": "claude-cli"} for m in models]}
            self._send_json(200, body)
            self._log("", started, 200)
        elif path in ("", "/v1"):
            self._send_json(200, {
                "name": "claude-cli-gateway",
                "endpoints": ["/v1/models", "/v1/chat/completions", "/health"],
                "default_model": self.server.default_model,
            })
            self._log("", started, 200)
        elif path == "/health":
            self._send_json(200, {"status": "ok"})
            self._log("", started, 200)
        else:
            self._send_json(404, error_body("not found", "not_found"))
            self._log("", started, 404)

    def do_POST(self) -> None:  # noqa: N802
        started = time.monotonic()
        self._body_read = False  # per request: one handler serves every request of a keep-alive connection
        if not self._check_request(started):
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        job = _Job()
        if path not in _CHAT_PATHS:
            self._send_json(404, error_body("not found", "not_found"))
            self._log(job.model, started, 404)
            return
        try:
            req = self._read_json_body()
            text, usage, calls = self._complete(req, job)
        except GatewayError as exc:
            self._send_json(exc.status, error_body(exc.message, exc.err_type))
            why = " ".join(p for p in (self._tool_log(job.spec, job.turn), f"error={exc.err_type}", exc.log_detail)
                           if p)
            self._log(job.model, started, exc.status, "".join(c if c.isprintable() else " " for c in why))
            return
        except Exception as exc:  # never leave the client without an answer
            try:
                self._send_json(500, error_body(f"internal error: {exc.__class__.__name__}", "internal_error"))
            except OSError:
                pass
            self._log(job.model, started, 500, " ".join(
                p for p in (self._tool_log(job.spec, job.turn), f"error=internal_error {exc.__class__.__name__}")
                if p))
            return
        if req.get("stream"):
            self._send_stream(req, job.model, text, usage, calls)
        else:
            self._send_json(200, completion_body(text, job.model, usage, calls))
        self._log(job.model, started, 200, self._tool_log(job.spec, job.turn))

    def _read_json_body(self) -> dict[str, Any]:
        """The request body as a JSON object with a 'messages' list; GatewayError 400/415 otherwise."""
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise GatewayError(415, "Content-Type must be application/json", INVALID_REQUEST)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise GatewayError(400, "invalid Content-Length", INVALID_REQUEST)
        if length <= 0 or length > MAX_BODY:
            raise GatewayError(400, "missing or too large request body", INVALID_REQUEST)
        self._body_read = True
        try:
            req = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GatewayError(400, "request body is not valid JSON", INVALID_REQUEST)
        if not isinstance(req, dict) or not isinstance(req.get("messages"), list):
            raise GatewayError(400, "'messages' must be a list", INVALID_REQUEST)
        return req

    def _complete(self, req: dict[str, Any], job: _Job) -> tuple[str | None, dict[str, Any], Any]:
        """Run one chat request: (text, CLI usage, OpenAI tool_calls or None). Fills ``job`` as it goes."""
        job.model = str(req.get("model") or self.server.default_model)
        if not valid_model(job.model):
            raise GatewayError(400, f"unknown model '{job.model}' (use haiku/sonnet/opus or a claude-* id)",
                               INVALID_REQUEST)
        job.spec = tool_spec(req)
        if job.spec is None:  # plain chat path, unchanged
            prompt = flatten_messages(req["messages"])
            if not prompt.strip():
                raise GatewayError(400, "no text in messages", INVALID_REQUEST)
        else:
            prompt = render_tool_prompt(req["messages"], job.spec)
        slots = self.server.slots
        if not slots.acquire(timeout=self.server.timeout):
            raise GatewayError(503, "too many concurrent requests; try again later", "overloaded")
        try:
            if job.spec is None:
                result = self.server.runner(prompt, job.model, self.server.claude_bin, self.server.timeout)
                return result["text"], result["usage"], None
            run_tool_turn(self.server.runner, prompt, job.model, self.server.claude_bin, self.server.timeout,
                          job.spec, run_kw=self.server.tool_run_kw, stats=job.turn)
            return job.turn["content"], job.turn["usage"], openai_tool_calls(job.turn["calls"]) or None
        finally:
            slots.release()

    def _send_stream(self, req: dict[str, Any], model: str, text: str | None, usage: dict[str, Any],
                     calls: Any) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            opts = req.get("stream_options")
            want_usage = isinstance(opts, dict) and bool(opts.get("include_usage"))
            for event in sse_events(text, model, calls, openai_usage(usage) if want_usage else None):
                self.wfile.write(event)
            self.wfile.flush()
        except OSError:
            pass  # client went away
        self.close_connection = True

    @staticmethod
    def _tool_log(spec: ToolSpec | None, turn: dict[str, Any]) -> str:
        """Counts only (never prompt or argument text): tools=N calls=K retry=0/1 [form=native|salvaged]."""
        if spec is None:
            return ""
        line = f"tools={len(spec.tools)} calls={len(turn.get('calls') or [])} retry={turn.get('retries', 0)}"
        form = turn.get("form")
        return f"{line} form={form}" if form in ("native", "salvaged") else line


class GatewayServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that refuses a second bind on the same port.

    On Windows SO_REUSEADDR lets two processes bind the same address, so it is
    turned off there and SO_EXCLUSIVEADDRUSE is used instead. POSIX keeps the
    default SO_REUSEADDR (it only allows rebinding a port in TIME_WAIT).
    """

    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if os.name == "nt" and exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()  # NOSONAR local gateway: plain HTTP on a loopback port by design


def make_server(port: int = DEFAULT_PORT, default_model: str = DEFAULT_MODEL, claude_bin: Any = None,
                timeout: float = DEFAULT_TIMEOUT, runner: Any = None, **options: Any) -> ThreadingHTTPServer:
    """Create the server bound to 127.0.0.1 (never another interface).

    Options: ``token`` (bearer token or None), ``flags`` (the startup probe result), ``max_concurrent``
    (default DEFAULT_MAX_CONCURRENT) and ``json_schema`` (default False). ``claude_bin`` may be a list (a fake
    CLI in tests). In tool mode the runner gets ``tool_run_kw``: the short --system-prompt line and, only when
    ``json_schema`` is True (off by default: the CLI's forced StructuredOutput tool can swallow the call), the
    fixed envelope --json-schema, each only when the startup probe lists the flag.
    """
    unknown = sorted(set(options) - _SERVER_OPTIONS)
    if unknown:
        raise TypeError(f"make_server() got an unexpected keyword argument '{unknown[0]}'")
    server = GatewayServer((HOST, port), GatewayHandler)
    server.daemon_threads = True
    server.default_model = default_model
    server.claude_bin = claude_bin or safe_which("claude") or "claude"
    server.timeout = timeout
    server.cli_flags = frozenset(options.get("flags") or ())  # probed once at startup, never again
    server.slots = threading.BoundedSemaphore(max(1, int(options.get("max_concurrent", DEFAULT_MAX_CONCURRENT))))
    server.runner = runner or (lambda prompt, model, binary, tmo, **kw: run_claude(
        prompt, model, binary, tmo, server.cli_flags, **kw))
    server.tool_run_kw = {}
    if "--system-prompt" in server.cli_flags:
        server.tool_run_kw["system_prompt"] = SYSTEM_PROMPT_LINE
    if options.get("json_schema", False) and "--json-schema" in server.cli_flags:
        server.tool_run_kw["json_schema"] = ENVELOPE_SCHEMA
    server.token = options.get("token") or None
    return server
