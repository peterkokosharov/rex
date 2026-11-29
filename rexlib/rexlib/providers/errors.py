# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``ProviderError``: one exception for every failed model call, with a category a caller can act on.

Categories (``ProviderError.kind``) follow the HTTP meanings the provider API documentation gives (OpenAI and
Anthropic error-code pages): ``auth`` (401, 403: fix the key, do not retry), ``rate_limit`` (429: retry after
``retry_after`` seconds when the server sent ``Retry-After``), ``server`` (5xx, including Anthropic's 529
"overloaded"), ``timeout`` (408, or no answer in time), ``network`` (connect refused, connection lost),
``bad_request`` (any other 4xx: the request itself is wrong, every model would refuse it) and ``bad_response`` (the
server answered 2xx with something that is not the expected JSON). ``retryable`` is true for ``rate_limit``,
``server``, ``timeout`` and ``network``.

The message never contains the API key: a server that echoes the key in its error text gets it replaced by
``***`` before the text is stored.
"""

from __future__ import annotations

import email.utils
import time
from typing import Any

DETAIL_CHARS = 300  # server error text kept in the message (whitespace collapsed)


class ProviderError(RuntimeError):
    """A failed model call. ``status`` is the HTTP status (None for network errors and timeouts)."""

    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    SERVER = "server"
    TIMEOUT = "timeout"
    NETWORK = "network"
    BAD_REQUEST = "bad_request"
    BAD_RESPONSE = "bad_response"
    RETRYABLE_KINDS = frozenset({RATE_LIMIT, SERVER, TIMEOUT, NETWORK})

    def __init__(self, message: str, *, kind: str, status: int | None = None, retry_after: float | None = None,
                 detail: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        self.detail = detail

    @property
    def retryable(self) -> bool:
        return self.kind in self.RETRYABLE_KINDS

    def __repr__(self) -> str:
        return f"ProviderError({str(self)!r}, kind={self.kind!r}, status={self.status!r})"


def kind_for_status(status: int) -> str:
    """Category of an HTTP error status (>= 400)."""
    if status in (401, 403):
        return ProviderError.AUTH
    if status == 429:
        return ProviderError.RATE_LIMIT
    if status == 408:
        return ProviderError.TIMEOUT
    if status >= 500:
        return ProviderError.SERVER
    return ProviderError.BAD_REQUEST


def clip_detail(raw: Any, secret: str | None = None) -> str:
    """Server error text for a message: decoded, whitespace collapsed, ``secret`` masked, at most 300 chars."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    if secret:
        text = text.replace(secret, "***")
    return " ".join(text.split())[:DETAIL_CHARS]


def retry_after_seconds(value: str | None, now: float | None = None) -> float | None:
    """``Retry-After`` header (seconds or an HTTP date, RFC 9110 section 10.2.3) as seconds, or None."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(when.timestamp() - (time.time() if now is None else now), 0.0)


def http_error(status: int, url: str, body: Any = b"", headers: Any = None, secret: str | None = None) -> ProviderError:
    """``ProviderError`` for an HTTP error answer: ``HTTP <status> from <url>[: <detail>]``."""
    detail = clip_detail(body, secret)
    retry_after = None
    getter = getattr(headers, "get", None)
    if status == 429 and callable(getter):
        retry_after = retry_after_seconds(getter("Retry-After"))
    message = f"HTTP {status} from {url}" + (f": {detail}" if detail else "")
    return ProviderError(message, kind=kind_for_status(status), status=status, retry_after=retry_after, detail=detail)


def transport_error(exc: BaseException, url: str, secret: str | None = None) -> ProviderError:
    """``ProviderError`` for an exception raised by the HTTP backend (any backend: matched by type and name)."""
    is_timeout = isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()
    kind = ProviderError.TIMEOUT if is_timeout else ProviderError.NETWORK
    detail = clip_detail(f"{type(exc).__name__}: {exc}", secret)
    return ProviderError(f"{kind} error calling {url}: {detail}", kind=kind, detail=detail)
