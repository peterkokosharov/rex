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
from .errors import ProviderError, clip_detail, kind_for_status
from .http import CONNECT_TIMEOUT, StdlibHttp
from .transport import ApiKey, JsonEndpoint, check_endpoint, close_quietly

READ_TIMEOUT = 300.0  # seconds per read: long generations need a long read timeout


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
        self.api_base, query = wire.api_root(base_url)
        check_endpoint(self.api_base, api_key)
        self.model = model
        self.timeout = timeout
        self.deny = frozenset(deny)
        http = http_backend if http_backend is not None else StdlibHttp(connect_timeout)
        self._endpoint = JsonEndpoint(wire.endpoint(self.api_base, query, "/chat/completions"), api_key, timeout,
                                      http)

    def __repr__(self) -> str:
        return f"OpenAIChat({self.api_base!r}, model={self.model!r})"  # never the key

    def complete(self, request: ChatRequest) -> ChatCompletion:
        """One answer. ``ProviderError`` on an HTTP error, a transport failure or a body that is no completion."""
        ep = self._endpoint
        resp = ep.post(wire.build_payload(request, self.model, stream=False, deny=self.deny), self._headers(False),
                       stream=False)
        ep.raise_for_status(resp)
        data = ep.read_json(resp)
        try:
            return wire.parse_completion(data)
        except ValueError as exc:
            raise ep.bad_response(exc, getattr(resp, "status", None)) from exc

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        """Chunks as they arrive; the last one carries ``usage`` when the server sends it. The connection opens on
        the first ``next()`` and closes when the stream ends or the generator is closed. An endpoint that rejects
        ``stream_options`` is asked once more without it (no usage then). An error event in the stream raises."""
        resp = self._open_stream(wire.build_payload(request, self.model, stream=True, deny=self.deny))
        try:
            for line in self._endpoint.lines(resp):
                event = wire.parse_sse_line(line)
                if event == wire.STREAM_DONE:
                    return
                if isinstance(event, dict):
                    if event.get("error") and not event.get("choices"):
                        raise self._stream_error(event["error"])
                    yield wire.parse_chunk(event)
        finally:
            close_quietly(resp)

    def _headers(self, stream: bool) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self._endpoint.secret()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers

    def _open_stream(self, payload: dict[str, Any]) -> Any:
        ep = self._endpoint
        resp = ep.post(payload, self._headers(True), stream=True)
        if getattr(resp, "status", 200) == 400:
            detail = ep.error_body(resp)
            if not wire.rejects_stream_options(400, detail):
                ep.raise_for_status(resp, detail)
            payload = {k: v for k, v in payload.items() if k != "stream_options"}
            resp = ep.post(payload, self._headers(True), stream=True)
        ep.raise_for_status(resp)
        return resp

    def _stream_error(self, error: Any) -> ProviderError:
        info = error if isinstance(error, dict) else {"message": error}
        code = info.get("code")
        status = code if isinstance(code, int) and code >= 400 else None
        kind = kind_for_status(status) if status else ProviderError.SERVER
        detail = clip_detail(info.get("message") or info, self._endpoint.secret())
        return ProviderError(f"error event in the stream from {self._endpoint.url}: {detail}", kind=kind,
                             status=status, detail=detail)
