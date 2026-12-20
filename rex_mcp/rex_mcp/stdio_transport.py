# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""MCP over a child process: newline-delimited JSON-RPC 2.0 on stdin/stdout."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from abc import ABC, abstractmethod
from collections import deque
from typing import Any

from rexlib import proc as procutil
from rexlib.proc import drop_skip_env

from .models import McpError

MAX_LINE = 8 * 1024 * 1024  # bytes of one JSON-RPC line from a server's stdout (longer: the transport fails)
MAX_STDERR_LINE = 64 * 1024  # bytes kept of one stderr line (the rest of a longer line is dropped)
MAX_ERROR_MESSAGE = 500  # characters of a server-supplied JSON-RPC error message shown in an error
MAX_STDERR_TAIL = 2000  # characters of a server's stderr shown in an error (and so in logs)
_UNSAFE_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def clean_tail(text: str, limit: int = MAX_STDERR_TAIL) -> str:
    """Server output for messages: no control/bidi characters (ANSI escapes lose their ESC), last ``limit`` chars."""
    text = _UNSAFE_CHARS.sub("", text or "")
    return text if len(text) <= limit else "..." + text[-limit:]


class McpTransport(ABC):
    """Abstract transport for MCP communication."""

    @abstractmethod
    def send(self, message: dict[str, Any]) -> None:
        pass

    @abstractmethod
    def close(self) -> None:
        pass


class StdioTransport(McpTransport):
    """Stdio transport for local MCP servers (newline-delimited JSON-RPC 2.0).

    A reader thread routes responses to waiting callers by id, answers requests the server
    sends us (``ping`` -> ``{}``, anything else -> error -32601) and fails every pending call
    at once when the server's stdout closes. A second thread drains stderr into a ring buffer
    so a chatty server never blocks; the last lines are available via ``stderr_tail()``.
    """

    STDERR_LINES = 50

    def __init__(self, command: list[str], env: dict[str, str] | None = None,
                 cwd: str | None = None) -> None:
        if not command:
            raise ValueError("MCP stdio command is empty")
        command = list(command)
        if not os.path.dirname(command[0]) and not (os.altsep and os.altsep in command[0]):
            resolved = procutil.safe_which(command[0], exclude=(cwd,) if cwd else ())
            if resolved is None:
                raise FileNotFoundError(f"MCP server command not found on PATH: {command[0]}")
            command[0] = resolved
        full_env = drop_skip_env({**os.environ, **{str(k): str(v) for k, v in (env or {}).items()}})
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=full_env,
            cwd=cwd,
            **procutil.popen_group_kwargs(),
        )  # binary pipes: Windows text mode would write CRLF, we want exactly one LF
        self._lock = threading.Lock()  # guards writes and the pending table
        self._pending: dict[int, _Pending] = {}
        self._request_id = 0
        self._eof = False
        self._fail_reason = ""
        self._stderr: deque[str] = deque(maxlen=self.STDERR_LINES)
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._reader.start()
        self._stderr_thread.start()

    # -- background threads -------------------------------------------------

    def _read_loop(self) -> None:
        try:
            stdout = self._proc.stdout
            while True:
                raw = stdout.readline(MAX_LINE + 1)  # type: ignore[union-attr]
                if not raw:
                    break
                if len(raw) > MAX_LINE and not raw.endswith(b"\n"):
                    self._fail_reason = f"MCP server sent a stdout line longer than {MAX_LINE} bytes"
                    procutil.kill_tree(self._proc)
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    self._dispatch(msg)
        except (OSError, ValueError):
            pass
        finally:
            self._fail_all()

    def _dispatch(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        if method is not None:
            if "id" in msg:  # server request: must be answered or the server may hang
                if method == "ping":
                    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
                else:
                    reply = {"jsonrpc": "2.0", "id": msg["id"],
                             "error": {"code": -32601, "message": f"Method not found: {method}"}}
                try:
                    self.send(reply)
                except Exception:
                    pass
            return  # notifications from the server are ignored
        rid = msg.get("id")
        if not isinstance(rid, (str, int)):
            return  # unhashable or odd id (list, dict): not ours, ignore
        with self._lock:
            pending = self._pending.get(rid)
        if pending is not None:
            pending.response = msg
            pending.event.set()

    def _fail_all(self) -> None:
        with self._lock:
            self._eof = True
            waiting = list(self._pending.values())
        for pending in waiting:
            pending.event.set()

    def _drain_stderr(self) -> None:
        try:
            stderr = self._proc.stderr
            while True:
                raw = stderr.readline(MAX_STDERR_LINE)  # type: ignore[union-attr]
                if not raw:
                    break
                if not raw.endswith(b"\n"):  # over-long line: keep its head, drop the rest of it
                    while True:
                        rest = stderr.readline(MAX_STDERR_LINE)  # type: ignore[union-attr]
                        if not rest or rest.endswith(b"\n"):
                            break
                self._stderr.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        except (OSError, ValueError):
            pass

    # -- public API -----------------------------------------------------------

    def stderr_tail(self) -> str:
        """The last lines the server wrote to stderr (up to 50, raw; callers that show it use clean_tail)."""
        return "\n".join(self._stderr)

    @property
    def alive(self) -> bool:
        return self._proc.poll() is None and not self._eof

    def send(self, message: dict[str, Any]) -> None:
        data = (json.dumps(message) + "\n").encode("utf-8")
        with self._lock:
            try:
                self._proc.stdin.write(data)  # type: ignore[union-attr]
                self._proc.stdin.flush()  # type: ignore[union-attr]
            except (OSError, ValueError) as exc:
                raise McpError(f"MCP server is gone: {exc}") from exc

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a notification (no id, no response)."""
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> Any:
        """Send a request and wait for its response."""
        pending = _Pending()
        with self._lock:
            if self._eof:
                raise McpError(self._gone_message())
            self._request_id += 1
            req_id = self._request_id
            self._pending[req_id] = pending
        try:
            self.send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            if not pending.event.wait(timeout):
                raise TimeoutError(f"MCP request {method} timed out after {timeout:g}s")
            if pending.response is None:  # woken by EOF
                raise McpError(self._gone_message())
            if "error" in pending.response:
                err = pending.response["error"]
                message = err.get("message", err) if isinstance(err, dict) else err
                raise McpError(f"MCP error: {clean_tail(str(message), MAX_ERROR_MESSAGE)}")
            return pending.response.get("result")
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

    def _gone_message(self) -> str:
        tail = clean_tail(self.stderr_tail())
        msg = self._fail_reason or "MCP server exited"
        return f"{msg}; stderr: {tail}" if tail else msg

    def close(self, grace: float = 5.0) -> None:
        proc = self._proc
        try:
            if proc.stdin:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=grace)  # a well-behaved server exits when its stdin closes
        except subprocess.TimeoutExpired:
            procutil.kill_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        self._fail_all()


class _Pending:
    """One in-flight request."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.response: dict[str, Any] | None = None
