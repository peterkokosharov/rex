# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""JSON over HTTP for the providers: one POST endpoint, its key, its errors. Shared by ``OpenAIChat`` and
``AnthropicMessages``; every failure leaves as a ``ProviderError`` and every response is closed.

The key is resolved once per request (``resolve_key``) and that same value is sent and masked in errors; a
failing key resolver raises ``ProviderError`` (``auth``) before anything is sent. Errors and ``repr`` show the
URL through ``display_url`` (no user info, credential-like query values masked).
"""

from __future__ import annotations

import ipaddress
import json
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from .errors import ProviderError, display_url, http_error, transport_error, url_secrets

ApiKey = str | Callable[[], str | None] | None


def is_loopback(host: str) -> bool:
    """True for a loopback IP literal (127.0.0.0/8, ::1) or exactly ``localhost``; never for a name that only
    looks like one (``127.evil.example``, ``evil.localhost``)."""
    try:
        ip = ipaddress.ip_address(host)
        mapped = getattr(ip, "ipv4_mapped", None)  # ::ffff:127.0.0.1 is loopback too
        return ip.is_loopback or bool(mapped and mapped.is_loopback)
    except ValueError:
        return host.lower() == "localhost"


def check_endpoint(url: str, api_key: ApiKey) -> None:
    """``ValueError`` unless ``url`` is http(s) and credentials (the key, URL user info, credential-like query
    values such as ``?key=``) would go over https or to a loopback host."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError(f"base_url must start with http:// or https://, got {display_url(url)!r}")
    if (api_key or url_secrets(url)) and parts.scheme != "https" and not is_loopback(parts.hostname or ""):
        raise ValueError(f"refusing to send credentials over plain http to {parts.hostname} (use https)")


def close_quietly(resp: Any) -> None:
    close = getattr(resp, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


class JsonEndpoint:
    """``POST url`` with a JSON body through ``http`` (any backend with the ``request`` method)."""

    def __init__(self, url: str, api_key: ApiKey, timeout: float, http: Any) -> None:
        self.url = url
        self.shown_url = display_url(url)
        self.timeout = timeout
        self._key = api_key
        self._http = http

    def resolve_key(self) -> str | None:
        """The key for one request (a resolver is called once); None when there is none."""
        if not callable(self._key):
            return self._key or None
        try:
            key = self._key()
        except Exception as exc:
            raise ProviderError(f"the API key resolver failed ({type(exc).__name__})",
                                kind=ProviderError.AUTH) from exc
        return key or None

    def post(self, payload: Any, headers: dict[str, str], stream: bool, key: str | None) -> Any:
        """Send; a transport failure becomes a ``ProviderError`` (``network``, ``timeout`` or ``tls``)."""
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        try:
            return self._http.request("POST", self.url, headers=headers, body=body, timeout=self.timeout,
                                      stream=stream)
        except Exception as exc:
            raise transport_error(exc, self.url, key) from exc

    def error_body(self, resp: Any) -> bytes:
        """The body of an error answer (b"" when unreadable); closes the response."""
        try:
            raw = resp.read()
        except Exception:
            raw = b""
        finally:
            close_quietly(resp)
        return raw if isinstance(raw, bytes) else b""

    def raise_for_status(self, resp: Any, key: str | None, body: bytes | None = None) -> None:
        """Nothing for 2xx; otherwise ``ProviderError`` (HTTP error, or ``bad_response`` for 1xx/3xx)."""
        status = getattr(resp, "status", 200)
        if isinstance(status, int) and 200 <= status < 300:
            return
        detail = self.error_body(resp) if body is None else body
        if isinstance(status, int) and status >= 400:
            raise http_error(status, self.url, detail, getattr(resp, "headers", None), key)
        raise ProviderError(f"unexpected HTTP {status} from {self.shown_url}", kind=ProviderError.BAD_RESPONSE,
                            status=status if isinstance(status, int) else None)

    def read_json(self, resp: Any, key: str | None) -> Any:
        """The decoded JSON body of a 2xx answer; closes the response."""
        try:
            raw = resp.read()
        except Exception as exc:
            raise transport_error(exc, self.url, key) from exc
        finally:
            close_quietly(resp)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise self.bad_response(exc, getattr(resp, "status", None)) from exc

    def bad_response(self, exc: Exception, status: int | None = None) -> ProviderError:
        return ProviderError(f"unexpected answer from {self.shown_url}: {exc}", kind=ProviderError.BAD_RESPONSE,
                             status=status, detail=str(exc)[:300])

    def events(self, resp: Any, key: str | None, deadline: float | None) -> Iterator[tuple[str, str]]:
        """(event, data) pairs of an event-stream body: ``lines`` under ``guard_lines`` (the read timeout as the
        idle limit for data, ``deadline`` for the whole stream), parsed by ``rexlib.wire.sse``."""
        from ..wire.sse import sse_events  # local: rexlib.wire imports this package

        return sse_events(guard_lines(self.lines(resp, key), self.timeout, deadline, self.shown_url))

    def lines(self, resp: Any, key: str | None) -> Iterator[str]:
        """The response lines; a transport failure while reading becomes a ``ProviderError``."""
        lines = resp.iter_lines()
        while True:
            try:
                line = next(lines)
            except StopIteration:
                return
            except Exception as exc:
                raise transport_error(exc, self.url, key) from exc
            yield line


CHUNK_ERRORS = (ValueError, TypeError, KeyError, AttributeError)  # a JSON shape no server sends


def guard_lines(lines: Iterable[str], idle: float | None, deadline: float | None, shown_url: str,
                clock: Callable[[], float] = time.monotonic) -> Iterator[str]:
    """``lines`` of an event stream with two time rules, checked as each line arrives: no ``data:`` line for
    ``idle`` seconds (the read timeout) raises ``ProviderError`` (``timeout``) even when comment keep-alives keep
    the connection busy, and the whole stream taking longer than ``deadline`` seconds (None: no limit) raises
    too. A read that blocks is bounded by the socket's read timeout, so each rule fires at most that late."""
    start = last_data = clock()
    for line in lines:
        now = clock()
        if deadline is not None and now - start > deadline:
            raise ProviderError(f"the stream from {shown_url} took longer than {deadline:g} s",
                                kind=ProviderError.TIMEOUT)
        if line.startswith("data"):
            last_data = now
        elif idle is not None and now - last_data > idle:
            raise ProviderError(f"no data from {shown_url} for {idle:g} s (only keep-alives)",
                                kind=ProviderError.TIMEOUT)
        yield line
