# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""JSON over HTTP for the providers: one POST endpoint, its key, its errors. Shared by ``OpenAIChat`` and
``AnthropicMessages``; every failure leaves as a ``ProviderError`` and every response is closed."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

from .errors import ProviderError, http_error, transport_error

ApiKey = str | Callable[[], str | None] | None
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


def is_loopback(host: str) -> bool:
    return host in _LOOPBACK or host.startswith("127.") or host.endswith(".localhost")


def check_endpoint(url: str, api_key: ApiKey) -> None:
    """``ValueError`` unless ``url`` is http(s) and a key would go over https or to a loopback host."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError(f"base_url must start with http:// or https://, got {url!r}")
    if api_key and parts.scheme != "https" and not is_loopback(parts.hostname or ""):
        raise ValueError(f"refusing to send an API key over plain http to {parts.hostname} (use https)")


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
        self.timeout = timeout
        self._key = api_key
        self._http = http

    def secret(self) -> str | None:
        """The key now (a resolver is called each time); None when there is none."""
        key = self._key() if callable(self._key) else self._key
        return key or None

    def post(self, payload: Any, headers: dict[str, str], stream: bool) -> Any:
        """Send; a transport failure becomes a ``ProviderError`` (``network`` or ``timeout``)."""
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        try:
            return self._http.request("POST", self.url, headers=headers, body=body, timeout=self.timeout,
                                      stream=stream)
        except ProviderError:
            raise
        except Exception as exc:
            raise transport_error(exc, self.url, self.secret()) from exc

    def error_body(self, resp: Any) -> bytes:
        """The body of an error answer (b"" when unreadable); closes the response."""
        try:
            raw = resp.read()
        except Exception:
            raw = b""
        finally:
            close_quietly(resp)
        return raw if isinstance(raw, bytes) else b""

    def raise_for_status(self, resp: Any, body: bytes | None = None) -> None:
        """Nothing for 2xx; otherwise ``ProviderError`` (HTTP error, or ``bad_response`` for 1xx/3xx)."""
        status = getattr(resp, "status", 200)
        if isinstance(status, int) and 200 <= status < 300:
            return
        detail = self.error_body(resp) if body is None else body
        if isinstance(status, int) and status >= 400:
            raise http_error(status, self.url, detail, getattr(resp, "headers", None), self.secret())
        raise ProviderError(f"unexpected HTTP {status} from {self.url}", kind=ProviderError.BAD_RESPONSE,
                            status=status if isinstance(status, int) else None)

    def read_json(self, resp: Any) -> Any:
        """The decoded JSON body of a 2xx answer; closes the response."""
        try:
            raw = resp.read()
        except Exception as exc:
            raise transport_error(exc, self.url, self.secret()) from exc
        finally:
            close_quietly(resp)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise self.bad_response(exc, getattr(resp, "status", None)) from exc

    def bad_response(self, exc: Exception, status: int | None = None) -> ProviderError:
        return ProviderError(f"unexpected answer from {self.url}: {exc}", kind=ProviderError.BAD_RESPONSE,
                             status=status, detail=str(exc)[:300])

    def lines(self, resp: Any) -> Iterator[str]:
        """The response lines; a transport failure while reading becomes a ``ProviderError``."""
        lines = resp.iter_lines()
        while True:
            try:
                line = next(lines)
            except StopIteration:
                return
            except Exception as exc:
                raise transport_error(exc, self.url, self.secret()) from exc
            yield line
