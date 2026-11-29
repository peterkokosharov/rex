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

import json
from collections.abc import Iterable, Iterator
from typing import Any

from ..messages import ChatCompletion, ChatCompletionChunk
from ..wire import anthropic_messages as wire
from .base import ChatRequest
from .http import CONNECT_TIMEOUT, StdlibHttp
from .openai import READ_TIMEOUT
from .transport import ApiKey, JsonEndpoint, check_endpoint, close_quietly

_ALWAYS_SENT = frozenset({"model", "messages", "max_tokens", "stream"})


class AnthropicMessages:
    """``complete(request)`` and ``stream(request)`` over ``POST <base>/v1/messages``.

    ``base_url``: the API host, with or without ``/v1``. ``api_key``, ``timeout``, ``connect_timeout`` and
    ``http_backend`` work as for ``OpenAIChat``. ``max_tokens`` (required by Anthropic) comes from the request,
    else from the model name (``rexlib.wire.anthropic_messages.model_max_tokens``). ``request.extra`` fields
    (``thinking``, ``metadata``, ``top_k`` ...) are added to the request unless ``deny`` names them.
    """

    def __init__(self, base_url: str, api_key: ApiKey, model: str, *, timeout: float = READ_TIMEOUT,
                 connect_timeout: float = CONNECT_TIMEOUT, http_backend: Any = None,
                 deny: Iterable[str] = frozenset()) -> None:
        self.api_base = base_url.strip().rstrip("/").removesuffix("/v1")
        check_endpoint(self.api_base, api_key)
        self.model = model
        self.timeout = timeout
        self.deny = frozenset(deny)
        http = http_backend if http_backend is not None else StdlibHttp(connect_timeout)
        self._endpoint = JsonEndpoint(self.api_base + "/v1/messages", api_key, timeout, http)

    def __repr__(self) -> str:
        return f"AnthropicMessages({self.api_base!r}, model={self.model!r})"  # never the key

    def complete(self, request: ChatRequest) -> ChatCompletion:
        """One answer (OpenAI shape, usage with cache tokens). ``ProviderError`` on failure."""
        ep = self._endpoint
        resp = ep.post(self._payload(request, stream=False), self._headers(False), stream=False)
        ep.raise_for_status(resp)
        data = ep.read_json(resp)
        try:
            return wire.parse_message(data)
        except ValueError as exc:
            raise ep.bad_response(exc, getattr(resp, "status", None)) from exc

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        """Chunks as they arrive; the last one carries the finish reason and usage. An ``error`` event raises."""
        ep = self._endpoint
        resp = ep.post(self._payload(request, stream=True), self._headers(True), stream=True)
        try:
            ep.raise_for_status(resp)
            chunks = wire.events_to_chunks(wire.sse_events(ep.lines(resp)), request.model or self.model)
            while True:
                try:
                    chunk = next(chunks)
                except StopIteration:
                    return
                except json.JSONDecodeError as exc:
                    raise ep.bad_response(exc) from exc
                yield ChatCompletionChunk.from_dict(chunk)
        finally:
            close_quietly(resp)

    def _payload(self, request: ChatRequest, stream: bool) -> dict[str, Any]:
        payload = wire.build_request(wire.chat_body(request, self.model), stream=stream)
        for key, value in request.extra.items():
            payload.setdefault(key, value)
        return {k: v for k, v in payload.items() if k in _ALWAYS_SENT or k not in self.deny}

    def _headers(self, stream: bool) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "anthropic-version": wire.ANTHROPIC_VERSION}
        key = self._endpoint.secret()
        if key:
            headers["x-api-key"] = key
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers
