# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""MCP over streamable HTTP (one POST per message; JSON or SSE replies)."""

from __future__ import annotations

import json
import threading
from typing import Any, Optional

from .stdio_transport import MCPTransport
from .models import McpError

MAX_HTTP_REPLY = 8 * 1024 * 1024  # bytes of one HTTP reply


class _NoRedirect:
    """urllib redirect handler that refuses every redirect: a redirect to another host would carry the
    configured headers (Authorization) along."""

    @staticmethod
    def opener() -> Any:
        import urllib.request

        class Refuse(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
                return None  # urllib then raises HTTPError with the 3xx code

        return urllib.request.build_opener(Refuse)


class HttpTransport(MCPTransport):
    """Streamable HTTP transport: every message is a POST; the reply is JSON or a short SSE stream.

    Blocking (urllib, stdlib), one request at a time. Keeps the ``Mcp-Session-Id`` the server hands out and
    ends the session with DELETE on close. Only http(s) URLs are accepted.
    """

    def __init__(self, url: str, headers: dict[str, str] | None = None, timeout: float = 30.0) -> None:
        if not url.lower().startswith(("http://", "https://")):  # NOSONAR S5332 - scheme check of a user-given URL (loopback MCP servers use http)
            raise ValueError(f"MCP http url must start with http:// or https://: {url}")
        self._url = url
        self._headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self._timeout = timeout
        self._session: str | None = None
        self._request_id = 0
        self._lock = threading.Lock()
        self._opener = _NoRedirect.opener()

    alive = True

    def stderr_tail(self) -> str:
        return ""

    def _post(self, message: dict[str, Any], timeout: float) -> list[dict[str, Any]]:
        import urllib.error
        import urllib.request
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   **self._headers}
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        req = urllib.request.Request(self._url, data=json.dumps(message).encode("utf-8"),
                                     headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=timeout) as resp:  # user-configured URL; redirects refused
                self._session = resp.headers.get("Mcp-Session-Id") or self._session
                ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                raw = resp.read(MAX_HTTP_REPLY + 1)
                if len(raw) > MAX_HTTP_REPLY:
                    raise McpError(f"MCP http reply larger than {MAX_HTTP_REPLY // (1024 * 1024)} MB; refused")
                body = raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise McpError(f"MCP http error {exc.code}: redirects are not followed "
                                   "(configure the final URL)") from exc
            raise McpError(f"MCP http error {exc.code}") from exc
        except OSError as exc:
            if "timed out" in str(exc):
                raise TimeoutError(f"MCP request {message.get('method')} timed out after {timeout:g}s") from exc
            raise McpError(f"MCP server is gone: {exc}") from exc
        out: list[dict[str, Any]] = []
        if ctype == "text/event-stream":
            for line in body.splitlines():
                if line.startswith("data:"):
                    try:
                        out.append(json.loads(line[5:].strip()))
                    except json.JSONDecodeError:
                        pass
        elif body.strip():
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                return out
            out = parsed if isinstance(parsed, list) else [parsed]
        return [m for m in out if isinstance(m, dict)]

    def send(self, message: dict[str, Any]) -> None:
        self._post(message, self._timeout)

    def receive(self) -> Optional[dict[str, Any]]:
        return None

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        with self._lock:
            self._post(msg, self._timeout)

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> Any:
        with self._lock:
            self._request_id += 1
            rid = self._request_id
            replies = self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}, timeout)
        for msg in replies:
            if msg.get("id") == rid and "method" not in msg:
                if "error" in msg:
                    err = msg["error"]
                    raise McpError(f"MCP error: {err.get('message', err) if isinstance(err, dict) else err}")
                return msg.get("result")
        raise McpError(f"MCP server sent no answer to {method}")

    def close(self) -> None:
        if not self._session:
            return
        import urllib.request
        req = urllib.request.Request(self._url, headers={**self._headers, "Mcp-Session-Id": self._session},
                                     method="DELETE")
        try:
            self._opener.open(req, timeout=3).close()
        except Exception:
            pass
        self._session = None
