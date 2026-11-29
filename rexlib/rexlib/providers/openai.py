# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``OpenAIChat``: a client for any OpenAI Chat Completions endpoint, built from plain arguments.

OpenAI itself, OpenRouter, Gemini's OpenAI compatibility endpoint, NVIDIA, Ollama, LiteLLM, vLLM and local
proxies speak this wire (public API documentation of each). No configuration file and no environment is read: the
caller passes the base URL, the key (or a function that returns it) and the model. One HTTP attempt per call; on
failure a ``ProviderError`` says whether a retry makes sense (``retryable``, ``retry_after``), so retries and
fallback stay the caller's (or the gateway's) choice.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from ..messages import ChatCompletion, ChatCompletionChunk
from ..wire import openai_chat as wire
from .base import ChatRequest
from .errors import ProviderError, clip_detail, http_error, kind_for_status, transport_error
from .http import CONNECT_TIMEOUT, StdlibHttp

READ_TIMEOUT = 300.0  # seconds per read: long generations need a long read timeout
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})

ApiKey = str | Callable[[], str | None] | None


def _is_loopback(host: str) -> bool:
    return host in _LOOPBACK or host.startswith("127.") or host.endswith(".localhost")


class OpenAIChat:
    """``complete(request)`` and ``stream(request)`` over ``POST <base>/chat/completions``.

    ``base_url``: a bare host gets ``/v1``; any other path is the API root (``.../v1beta/openai``); a query string
    is kept. ``api_key``: the key, a function called before every request (key rotation, a keystore), or None/""
    for endpoints without a key; a key is sent only over https or to a loopback host. ``timeout`` is the read
    timeout, ``connect_timeout`` applies to the built-in backend (another ``http_backend``, e.g.
    ``kikolib.http.client()``, uses its own). ``deny``: request keys never sent to this provider (top-level fields
    and message keys; see ``rexlib.wire.openai_chat.DENY_LISTS``).
    """

    def __init__(self, base_url: str, api_key: ApiKey, model: str, *, timeout: float = READ_TIMEOUT,
                 connect_timeout: float = CONNECT_TIMEOUT, http_backend: Any = None,
                 deny: Iterable[str] = frozenset()) -> None:
        self.api_base, self._query = wire.api_root(base_url)
        parts = urlsplit(self.api_base)
        if parts.scheme not in ("http", "https"):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if api_key and parts.scheme != "https" and not _is_loopback(parts.hostname or ""):
            raise ValueError(f"refusing to send an API key over plain http to {parts.hostname} (use https)")
        self.model = model
        self.timeout = timeout
        self.deny = frozenset(deny)
        self._key = api_key
        self._http = http_backend if http_backend is not None else StdlibHttp(connect_timeout)
        self._url = wire.endpoint(self.api_base, self._query, "/chat/completions")

    def __repr__(self) -> str:
        return f"OpenAIChat({self.api_base!r}, model={self.model!r})"  # never the key

    def complete(self, request: ChatRequest) -> ChatCompletion:
        """One answer. ``ProviderError`` on an HTTP error, a transport failure or a body that is no completion."""
        body = self._body(request, stream=False)
        resp = self._post(body, stream=False)
        self._raise_for_status(resp)
        try:
            raw = resp.read()
        except Exception as exc:
            raise transport_error(exc, self._url, self._secret()) from exc
        finally:
            _close(resp)
        try:
            return wire.parse_completion(json.loads(raw))
        except ValueError as exc:  # JSONDecodeError is a ValueError
            raise ProviderError(f"unexpected answer from {self._url}: {exc}", kind=ProviderError.BAD_RESPONSE,
                                status=resp.status, detail=str(exc)[:300]) from exc

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        """Chunks as they arrive; the last one carries ``usage`` when the server sends it. The connection opens on
        the first ``next()`` and closes when the stream ends or the generator is closed. An endpoint that rejects
        ``stream_options`` is asked once more without it (no usage then). An error event in the stream raises."""
        resp = self._open_stream(self._body(request, stream=True))
        try:
            for line in self._lines(resp):
                event = wire.parse_sse_line(line)
                if event == wire.STREAM_DONE:
                    return
                if isinstance(event, dict):
                    if event.get("error") and not event.get("choices"):
                        raise self._stream_error(event["error"])
                    yield wire.parse_chunk(event)
        finally:
            _close(resp)

    # --- internals --------------------------------------------------------------------------------------------

    def _secret(self) -> str | None:
        key = self._key() if callable(self._key) else self._key
        return key or None

    def _body(self, request: ChatRequest, stream: bool) -> bytes:
        payload = wire.build_payload(request, self.model, stream=stream, deny=self.deny)
        return json.dumps(payload).encode("utf-8")

    def _headers(self, stream: bool) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self._secret()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers

    def _post(self, body: bytes, stream: bool) -> Any:
        try:
            return self._http.request("POST", self._url, headers=self._headers(stream), body=body,
                                      timeout=self.timeout, stream=stream)
        except ProviderError:
            raise
        except Exception as exc:
            raise transport_error(exc, self._url, self._secret()) from exc

    def _error_body(self, resp: Any) -> bytes:
        try:
            raw = resp.read()
        except Exception:
            raw = b""
        finally:
            _close(resp)
        return raw if isinstance(raw, bytes) else b""

    def _raise_for_status(self, resp: Any, body: bytes | None = None) -> None:
        status = getattr(resp, "status", 200)
        if isinstance(status, int) and 200 <= status < 300:
            return
        detail = self._error_body(resp) if body is None else body
        if isinstance(status, int) and status >= 400:
            raise http_error(status, self._url, detail, getattr(resp, "headers", None), self._secret())
        raise ProviderError(f"unexpected HTTP {status} from {self._url}", kind=ProviderError.BAD_RESPONSE,
                            status=status if isinstance(status, int) else None)

    def _open_stream(self, body: bytes) -> Any:
        resp = self._post(body, stream=True)
        status = getattr(resp, "status", 200)
        if status == 400:
            detail = self._error_body(resp)
            if not wire.rejects_stream_options(status, detail):
                self._raise_for_status(resp, detail)
            resp = self._post(wire.without_stream_options(body), stream=True)
        self._raise_for_status(resp)
        return resp

    def _lines(self, resp: Any) -> Iterator[str]:
        lines = resp.iter_lines()
        while True:
            try:
                line = next(lines)
            except StopIteration:
                return
            except Exception as exc:
                raise transport_error(exc, self._url, self._secret()) from exc
            yield line

    def _stream_error(self, error: Any) -> ProviderError:
        info = error if isinstance(error, dict) else {"message": error}
        code = info.get("code")
        status = code if isinstance(code, int) and code >= 400 else None
        kind = kind_for_status(status) if status else ProviderError.SERVER
        detail = clip_detail(info.get("message") or info, self._secret())
        return ProviderError(f"error event in the stream from {self._url}: {detail}", kind=kind, status=status,
                             detail=detail)


def _close(resp: Any) -> None:
    close = getattr(resp, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass
