# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``AnthropicMessages``: a client for the Anthropic Messages API, same shape as ``OpenAIChat``.

Public source: the Anthropic API reference (``POST /v1/messages``, headers ``x-api-key`` and
``anthropic-version``, streaming events, errors). Requests and answers use rexlib's OpenAI-shaped types; the
mapping is ``rexlib.wire.anthropic_messages``. One HTTP attempt per call; failures raise ``ProviderError``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..messages import ChatCompletion, ChatCompletionChunk
from ..wire import anthropic_messages as wire
from .base import ChatRequest
from .errors import display_url
from .http import CONNECT_TIMEOUT, StdlibHttp
from .openai import READ_TIMEOUT
from .transport import CHUNK_ERRORS, ApiKey, JsonEndpoint, check_endpoint, close_quietly

_ALWAYS_SENT = frozenset({"model", "messages", "max_tokens", "stream"})


class AnthropicMessages:
    """``complete(request)`` and ``stream(request)`` over ``POST <base>/v1/messages``.

    ``base_url``: the API host, with or without ``/v1``. ``api_key``, ``timeout``, ``connect_timeout`` and
    ``http_backend`` work as for ``OpenAIChat``. ``max_tokens`` (required by Anthropic) comes from the request,
    else from the model name (``rexlib.wire.anthropic_messages.model_max_tokens``). The attribute
    ``stream_deadline``: as for ``OpenAIChat`` (seconds for a whole stream, None = no limit). ``request.extra`` fields
    (``thinking``, ``metadata``, ``top_k`` ...) are added to the request unless ``deny`` names them.
    """

    def __init__(self, base_url: str, api_key: ApiKey, model: str, *, timeout: float = READ_TIMEOUT,
                 connect_timeout: float = CONNECT_TIMEOUT, http_backend: Any = None,
                 deny: Iterable[str] | None = None) -> None:
        parts = urlsplit(base_url.strip())
        self.stream_deadline: float | None = None  # seconds for a whole stream; set after construction
        self.api_base = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/").removesuffix("/v1"), "", ""))
        check_endpoint(base_url.strip(), api_key)
        self.model = model
        self.timeout = timeout
        self.deny = frozenset(deny or ())
        http = http_backend if http_backend is not None else StdlibHttp(connect_timeout)
        url = self.api_base + "/v1/messages" + (f"?{parts.query}" if parts.query else "")
        self._endpoint = JsonEndpoint(url, api_key, timeout, http)

    def __repr__(self) -> str:
        return f"AnthropicMessages({display_url(self.api_base)!r}, model={self.model!r})"  # never a credential

    def complete(self, request: ChatRequest) -> ChatCompletion:
        """One answer (OpenAI shape, usage with cache tokens). ``ProviderError`` on failure."""
        ep = self._endpoint
        key = ep.resolve_key()
        resp = ep.post(self._payload(request, stream=False), self._headers(False, key), stream=False, key=key)
        ep.raise_for_status(resp, key)
        data = ep.read_json(resp, key)
        try:
            return wire.parse_message(data)
        except ValueError as exc:
            raise ep.bad_response(exc, getattr(resp, "status", None)) from exc

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        """Chunks as they arrive; the last one carries the finish reason and the usage (input and cache tokens from
        ``message_start``, output tokens from ``message_delta``; no usage when the stream sent none). An ``error``
        event raises; a body that ends before ``message_stop`` (and without a stop reason) raises
        ``ProviderError`` (``network``). The response is closed when the stream ends or the generator is closed
        (also on ``KeyboardInterrupt``). Event data that is not JSON, or an event of a shape no server sends (a
        ``message`` that is no object, a ``delta`` list, a block without ``index``), raises ``ProviderError``
        (``bad_response``); no data event within the read timeout or a stream longer than ``stream_deadline``
        raises ``ProviderError`` (``timeout``)."""
        ep = self._endpoint
        key = ep.resolve_key()
        resp = ep.post(self._payload(request, stream=True), self._headers(True, key), stream=True, key=key)
        try:
            ep.raise_for_status(resp, key)
            chunks = wire.events_to_chunks(ep.events(resp, key, self.stream_deadline), request.model or self.model,
                                           strict=True)
            while True:
                try:
                    chunk = ChatCompletionChunk.from_dict(next(chunks))
                except StopIteration:
                    return
                except CHUNK_ERRORS as exc:  # broken JSON (a NUL byte, a cut object) or a shape no server sends
                    raise ep.bad_response(exc) from exc
                yield chunk
        finally:
            close_quietly(resp)

    def _payload(self, request: ChatRequest, stream: bool) -> dict[str, Any]:
        payload = wire.build_request(wire.chat_body(request, self.model), stream=stream)
        for key, value in request.extra.items():
            payload.setdefault(key, value)
        return {k: v for k, v in payload.items() if k in _ALWAYS_SENT or k not in self.deny}

    @staticmethod
    def _headers(stream: bool, key: str | None) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "anthropic-version": wire.ANTHROPIC_VERSION}
        if key:
            headers["x-api-key"] = key
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers
