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

from collections.abc import Iterable, Iterator
from typing import Any

from ..messages import ChatCompletion, ChatCompletionChunk
from ..wire import openai_chat as wire
from .base import ChatRequest
from .errors import ProviderError, clip_detail, display_url, kind_for_error
from .http import CONNECT_TIMEOUT, StdlibHttp
from .transport import CHUNK_ERRORS, ApiKey, JsonEndpoint, check_endpoint, close_quietly

READ_TIMEOUT = 300.0  # seconds per read: long generations need a long read timeout


class OpenAIChat:
    """``complete(request)`` and ``stream(request)`` over ``POST <base>/chat/completions``.

    ``base_url``: a bare host gets ``/v1``; any other path is the API root (``.../v1beta/openai``); a query string
    is kept. ``api_key``: the key, a function called before every request (key rotation, a keystore), or None/""
    for endpoints without a key; a key is sent only over https or to a loopback host. ``timeout`` is the read
    timeout, ``connect_timeout`` applies to the built-in backend (another ``http_backend``, e.g.
    ``kikolib.http.client()``, uses its own). ``deny``: request keys never sent to this provider (top-level fields,
    message keys, tool call keys; see ``rexlib.wire.openai_chat.DENY_LISTS``); None picks the list for the host
    (``DENY_LISTS["openai"]`` for api.openai.com, none otherwise). There is no overall deadline per call: a server
    that keeps sending is read until it stops (the read timeout bounds each silence), unless the attribute
    ``stream_deadline`` (seconds, default None = no limit; set it after construction) bounds a whole stream; a stream also fails when no data event (only keep-alive
    comments) arrives within the read timeout.
    """

    def __init__(self, base_url: str, api_key: ApiKey, model: str, *, timeout: float = READ_TIMEOUT,
                 connect_timeout: float = CONNECT_TIMEOUT, http_backend: Any = None,
                 deny: Iterable[str] | None = None) -> None:
        self.api_base, query = wire.api_root(base_url)
        self.stream_deadline: float | None = None  # seconds for a whole stream; set after construction
        check_endpoint(base_url.strip(), api_key)  # the full URL: credentials in the query count too
        self.model = model
        self.timeout = timeout
        self.deny = wire.default_deny(self.api_base) if deny is None else frozenset(deny)
        http = http_backend if http_backend is not None else StdlibHttp(connect_timeout)
        self._endpoint = JsonEndpoint(wire.endpoint(self.api_base, query, "/chat/completions"), api_key, timeout,
                                      http)

    def __repr__(self) -> str:
        return f"OpenAIChat({display_url(self.api_base)!r}, model={self.model!r})"  # never a credential

    def complete(self, request: ChatRequest) -> ChatCompletion:
        """One answer. ``ProviderError`` on an HTTP error, a transport failure or a body that is no completion."""
        ep = self._endpoint
        key = ep.resolve_key()
        resp = ep.post(wire.build_payload(request, self.model, stream=False, deny=self.deny),
                       self._headers(False, key), stream=False, key=key)
        ep.raise_for_status(resp, key)
        data = ep.read_json(resp, key)
        try:
            return wire.parse_completion(data)
        except ValueError as exc:
            raise ep.bad_response(exc, getattr(resp, "status", None)) from exc

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        """Chunks as they arrive; the last one carries ``usage`` when the server sends it (OpenAI sends it only
        for ``stream_options.include_usage``, which is asked for; without it the caller estimates). The connection
        opens on the first ``next()`` and closes when the stream ends or the generator is closed (also on
        ``KeyboardInterrupt``). An endpoint that rejects ``stream_options`` is asked once more without it. An error
        event raises; a body that ends with neither ``data: [DONE]`` nor a finish reason was cut off and raises
        ``ProviderError`` (``network``); event data that is not a JSON object, or a chunk of a shape no server sends,
        raises ``ProviderError`` (``bad_response``). Event parsing: ``rexlib.wire.sse`` (size limits, multi-line
        data); no data event within the read timeout (only keep-alives) or a stream longer than
        ``stream_deadline`` raises ``ProviderError`` (``timeout``)."""
        key = self._endpoint.resolve_key()
        resp = self._open_stream(wire.build_payload(request, self.model, stream=True, deny=self.deny), key)
        finished = False
        try:
            for _name, data in self._endpoint.events(resp, key, self.stream_deadline):
                event = self._event(data)
                if event == wire.STREAM_DONE:
                    return
                if isinstance(event, dict):
                    if event.get("error") and not event.get("choices"):
                        raise self._stream_error(event["error"], key)
                    chunk = self._chunk(event)
                    finished = finished or chunk.finish_reason is not None
                    yield chunk
            if not finished:
                raise ProviderError(f"the stream from {self._endpoint.shown_url} ended before [DONE] "
                                    "(connection cut)", kind=ProviderError.NETWORK)
        finally:
            close_quietly(resp)

    def _event(self, data: str) -> dict[str, Any] | str | None:
        """The decoded data of one event (None for empty data); not JSON, or JSON that is no object (a NUL byte,
        a cut-off object) raises ``ProviderError`` (``bad_response``)."""
        if not data.strip():
            return None
        event = wire.decode_sse_data(data)
        if event is None:
            raise self._endpoint.bad_response(ValueError("event data is not a JSON object"))
        return event

    def _chunk(self, event: dict[str, Any]) -> ChatCompletionChunk:
        try:
            chunk = wire.parse_chunk(event)
            _ = chunk.finish_reason, chunk.content
        except CHUNK_ERRORS as exc:
            raise self._endpoint.bad_response(exc) from exc
        return chunk

    @staticmethod
    def _headers(stream: bool, key: str | None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers

    def _open_stream(self, payload: dict[str, Any], key: str | None) -> Any:
        ep = self._endpoint
        resp = ep.post(payload, self._headers(True, key), stream=True, key=key)
        if getattr(resp, "status", 200) == 400:
            detail = ep.error_body(resp)
            if not wire.rejects_stream_options(400, detail):
                ep.raise_for_status(resp, key, detail)
            payload = {k: v for k, v in payload.items() if k != "stream_options"}
            resp = ep.post(payload, self._headers(True, key), stream=True, key=key)
        ep.raise_for_status(resp, key)
        return resp

    def _stream_error(self, error: Any, key: str | None) -> ProviderError:
        info = error if isinstance(error, dict) else {"message": error}
        code = info.get("code")
        status = code if isinstance(code, int) and not isinstance(code, bool) and code >= 400 else None
        detail = clip_detail(info.get("message") or info, key)
        return ProviderError(f"error event in the stream from {self._endpoint.shown_url}: {detail}",
                             kind=kind_for_error(code, info.get("type")), status=status, detail=detail)
