# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``ProviderError``: one exception for every failed model call, with a category a caller can act on.

Categories (``ProviderError.kind``) follow the HTTP meanings the provider API documentation gives (OpenAI and
Anthropic error-code pages): ``auth`` (401, 403: fix the key, do not retry), ``rate_limit`` (429: retry after
``retry_after`` seconds when the server sent ``Retry-After``), ``server`` (5xx, including Anthropic's 529
"overloaded"), ``timeout`` (408, or no answer in time), ``network`` (connect refused, connection lost),
``bad_request`` (any other 4xx: the request itself is wrong, every model would refuse it), ``bad_response`` (the
server answered with something that is not the expected JSON, or a line longer than the limit) and ``tls`` (the
server's certificate failed verification: a configuration or interception problem, never retried); the gateway
adds ``storage`` (its cost ledger failed) and ``unsupported`` (the call is not available, e.g. streaming through
the gateway before step ST2). ``retryable`` is true for ``rate_limit``, ``server``, ``timeout`` and ``network``.

The message never contains a credential: the URL is shown without user info and with credential-like query
values (``key``, ``token``, ``sig`` ...) replaced by ``***``, and a server that echoes the key or such a value in
its error text gets it replaced by ``***`` before the text is stored.
"""

from __future__ import annotations

import email.utils
import math
import ssl
import time
from collections.abc import Iterable, Mapping
from datetime import timezone
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DETAIL_CHARS = 300  # server error text kept in the message (whitespace collapsed)
RETRY_AFTER_MAX = 3600.0  # seconds; a longer Retry-After is capped (a broken or hostile server must not park us)
_CREDENTIAL_WORDS = ("key", "token", "secret", "sig", "auth", "password", "credential")


class ProviderError(RuntimeError):
    """A failed model call. ``status`` is the HTTP status (None for network errors and timeouts)."""

    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    SERVER = "server"
    TIMEOUT = "timeout"
    NETWORK = "network"
    BAD_REQUEST = "bad_request"
    BAD_RESPONSE = "bad_response"
    TLS = "tls"
    STORAGE = "storage"
    UNSUPPORTED = "unsupported"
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


# OpenAI-style error ``code`` / ``type`` strings (OpenAI error-code documentation; LiteLLM and OpenRouter use the
# same names) -> kind, for errors that arrive without an HTTP status (an error event inside a stream).
_CODE_KINDS: Mapping[str, str] = MappingProxyType({
    "invalid_api_key": ProviderError.AUTH, "authentication_error": ProviderError.AUTH,
    "permission_error": ProviderError.AUTH, "unauthorized": ProviderError.AUTH,
    "insufficient_quota": ProviderError.AUTH,  # billing: surface it, a retry cannot help
    "rate_limit_exceeded": ProviderError.RATE_LIMIT, "rate_limit_error": ProviderError.RATE_LIMIT,
    "context_length_exceeded": ProviderError.BAD_REQUEST, "invalid_request_error": ProviderError.BAD_REQUEST,
    "model_not_found": ProviderError.BAD_REQUEST, "not_found_error": ProviderError.BAD_REQUEST,
    "content_filter": ProviderError.BAD_REQUEST, "server_error": ProviderError.SERVER,
    "overloaded_error": ProviderError.SERVER, "api_error": ProviderError.SERVER,
})


def kind_for_error(code: Any, error_type: Any = None) -> str:
    """Kind of an error object without an HTTP status: an int ``code`` >= 400 as a status, else the known
    ``code`` or ``type`` string, else ``server``."""
    if isinstance(code, int) and not isinstance(code, bool) and code >= 400:
        return kind_for_status(code)
    for name in (code, error_type):
        if isinstance(name, str) and name.lower() in _CODE_KINDS:
            return _CODE_KINDS[name.lower()]
    return ProviderError.SERVER


def _is_credential_name(name: str) -> bool:
    lowered = name.lower()
    return any(word in lowered for word in _CREDENTIAL_WORDS)


def url_secrets(url: str) -> list[str]:
    """Credential values carried in a URL: the user-info user and password and credential-like query values."""
    parts = urlsplit(url)
    found = [v for v in (parts.username, parts.password) if v]
    found += [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if v and _is_credential_name(k)]
    return found


def display_url(url: str) -> str:
    """``url`` safe to show: no user info, credential-like query values replaced by ``***``."""
    parts = urlsplit(url)
    netloc = parts.netloc.rpartition("@")[2]
    query = urlencode([(k, "***" if _is_credential_name(k) else v)
                       for k, v in parse_qsl(parts.query, keep_blank_values=True)], safe="*")
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _secret_list(secrets: str | Iterable[str] | None) -> list[str]:
    if not secrets:
        return []
    return [secrets] if isinstance(secrets, str) else [s for s in secrets if s]


def clip_detail(raw: Any, secrets: str | Iterable[str] | None = None) -> str:
    """Server error text for a message: decoded, whitespace collapsed, ``secrets`` masked, at most 300 chars."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    for secret in sorted(_secret_list(secrets), key=len, reverse=True):
        text = text.replace(secret, "***")
    return " ".join(text.split())[:DETAIL_CHARS]


def retry_after_seconds(value: str | None, now: float | None = None) -> float | None:
    """``Retry-After`` header (seconds or an HTTP date, RFC 9110 section 10.2.3) as seconds in 0..3600, or None
    (missing, not a finite number, not a date). A date without a zone is taken as UTC."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = when.timestamp() - (time.time() if now is None else now)
    if not math.isfinite(seconds):
        return None
    return min(max(seconds, 0.0), RETRY_AFTER_MAX)


def http_error(status: int, url: str, body: Any = b"", headers: Any = None,
               secret: str | Iterable[str] | None = None) -> ProviderError:
    """``ProviderError`` for an HTTP error answer: ``HTTP <status> from <display url>[: <detail>]``.
    ``retry_after`` is read on 429, 503 and Anthropic's 529 "overloaded" (each may carry ``Retry-After``)."""
    detail = clip_detail(body, _secret_list(secret) + url_secrets(url))
    retry_after = None
    getter = getattr(headers, "get", None)
    if status in (429, 503, 529) and callable(getter):
        retry_after = retry_after_seconds(getter("Retry-After"))
    message = f"HTTP {status} from {display_url(url)}" + (f": {detail}" if detail else "")
    return ProviderError(message, kind=kind_for_status(status), status=status, retry_after=retry_after, detail=detail)


def transport_error(exc: BaseException, url: str, secret: str | Iterable[str] | None = None) -> ProviderError:
    """``ProviderError`` for an exception raised by the HTTP backend (any backend: matched by type and name;
    kikolib's ``TLSVerifyError`` and ``HttpTimeout`` included)."""
    if isinstance(exc, ProviderError):
        return exc
    name = type(exc).__name__.lower()
    if isinstance(exc, ssl.SSLCertVerificationError) or "tlsverify" in name or "certverif" in name:
        kind = ProviderError.TLS
    elif isinstance(exc, TimeoutError) or "timeout" in name:
        kind = ProviderError.TIMEOUT
    else:
        kind = ProviderError.NETWORK
    detail = clip_detail(f"{type(exc).__name__}: {exc}", _secret_list(secret) + url_secrets(url))
    return ProviderError(f"{kind} error calling {display_url(url)}: {detail}", kind=kind, detail=detail)
