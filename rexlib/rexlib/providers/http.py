# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""A minimal HTTP backend on ``http.client`` (stdlib) for the core tier's providers.

One connection per request, separate connect and read timeouts, TLS with the system's default certificate store,
no proxy support (the core reads no environment), lines (LF, CRLF or CR) capped at 1 MiB. There is no overall deadline: the read
timeout bounds each wait for data, not the whole answer. Any object with the same ``request`` method can replace it, for
example ``kikolib.http.client()`` (connection reuse, proxies, the Windows certificate store):

    request(method, url, headers=None, body=None, timeout=None, stream=False) -> response

where the response has ``status``, ``headers.get(name)``, ``read() -> bytes``, ``iter_lines() -> Iterator[str]``
and ``close()``.
"""

from __future__ import annotations

import http.client
import re
import ssl
from collections.abc import Iterator, Mapping
from urllib.parse import urlsplit

from .errors import ProviderError

CONNECT_TIMEOUT = 10.0
MAX_LINE_BYTES = 1024 * 1024  # one streamed line (one event's data)
READ_SIZE = 64 * 1024  # at most this much per read; whatever has arrived is passed on at once
CR, LF = b"\r", b"\n"
_LINE_END = re.compile(rb"\r\n|\r|\n")


class StdlibResponse:
    """An ``http.client`` response with the small interface the providers use."""

    def __init__(self, conn: http.client.HTTPConnection, resp: http.client.HTTPResponse) -> None:
        self._conn = conn
        self._resp = resp
        self.status = resp.status
        self.headers = resp.headers

    def read(self) -> bytes:
        try:
            return self._resp.read()
        finally:
            self.close()

    def iter_lines(self) -> Iterator[str]:
        """Lines without their line ending, decoded as UTF-8 (invalid bytes become U+FFFD). LF, CRLF and a lone CR
        each end a line (the event-stream format allows all three); a line is passed on as soon as its end has
        arrived, so a CR-only stream is read incrementally too (a CR at the end of a read ends the line, and an LF
        at the start of the next read is then the second half of a CRLF). A line over ``MAX_LINE_BYTES`` raises
        ``ProviderError`` (``bad_response``): no endpoint sends such lines, a broken or hostile one might."""
        buf, skip_lf = b"", False
        while True:
            data = self._resp.read1(READ_SIZE)
            if not data:
                if buf:
                    yield self._decode(buf)
                return
            if skip_lf and data.startswith(LF):
                data = data[1:]
            buf += data
            skip_lf = buf.endswith(CR)
            lines = _LINE_END.split(buf)
            buf = lines.pop()
            for line in lines:
                yield self._decode(line)
            if len(buf) > MAX_LINE_BYTES:
                raise self._too_long()

    def _decode(self, raw: bytes) -> str:
        if len(raw) > MAX_LINE_BYTES:
            raise self._too_long()
        return raw.decode("utf-8", "replace")

    def _too_long(self) -> ProviderError:
        return ProviderError(f"response line longer than {MAX_LINE_BYTES} bytes", kind=ProviderError.BAD_RESPONSE,
                             status=self.status)

    def close(self) -> None:
        self._resp.close()
        self._conn.close()


class StdlibHttp:
    """``request()`` over ``http.client``: ``connect_timeout`` for the connection, ``timeout`` for each read."""

    def __init__(self, connect_timeout: float = CONNECT_TIMEOUT, ssl_context: ssl.SSLContext | None = None) -> None:
        self.connect_timeout = connect_timeout
        self._ssl = ssl_context

    def request(self, method: str, url: str, headers: Mapping[str, str] | None = None, body: bytes | None = None,
                timeout: float | None = None, stream: bool = False) -> StdlibResponse:
        """Send one request. ``stream`` changes nothing here (the body is read lazily either way)."""
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn = self._connection(parts.scheme, parts.hostname or "", parts.port)
        try:
            try:
                conn.connect()
            except TimeoutError as exc:  # no connection at all: a network failure, not a slow answer
                raise ConnectionError(f"connect to {parts.hostname}:{parts.port} timed out") from exc
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            conn.request(method, path, body=body, headers=dict(headers or {}))
            return StdlibResponse(conn, conn.getresponse())
        except BaseException:
            conn.close()
            raise

    def _connection(self, scheme: str, host: str, port: int | None) -> http.client.HTTPConnection:
        if scheme == "https":
            context = self._ssl or ssl.create_default_context()
            return http.client.HTTPSConnection(host, port, timeout=self.connect_timeout, context=context)
        if scheme == "http":
            return http.client.HTTPConnection(host, port, timeout=self.connect_timeout)
        raise ValueError(f"unsupported URL scheme {scheme!r} (http or https)")

    def close(self) -> None:
        """Nothing to release (no pooled connections); present for interface parity."""

