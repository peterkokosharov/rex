# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The OpenAI Chat Completions wire as pure functions: JSON in, rexlib types out. No HTTP here.

Public source: the OpenAI API reference for ``POST /v1/chat/completions`` (request body, response object,
streamed chunk object, ``stream_options.include_usage``) and the server-sent events format (WHATWG HTML
section 9.2). Pass-through rule: the request builder sends everything it is given (message keys and ``extra``
fields) except the keys of a per-provider deny-list, so vendor extensions survive without a whitelist that would
need an update for every new field.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..messages import ChatCompletion, ChatCompletionChunk, ChatMessage
from ..providers.base import ChatRequest

STREAM_DONE = "[DONE]"  # the data of the last server-sent event of an OpenAI stream

# Provider name -> keys never sent (top-level request fields and top-level keys of each message). Everything else
# passes: Gemini's thought signatures, DeepSeek's reasoning_content, OpenRouter's reasoning_details stay. OpenAI's
# own API documents none of reasoning_content, reasoning_details or (tool call) extra_content in its message schema,
# so after a fallback from another vendor they are dropped for it.
DENY_LISTS: Mapping[str, frozenset[str]] = MappingProxyType({
    "openai-compatible": frozenset(),
    "openai": frozenset({"reasoning_content", "reasoning_details", "extra_content"}),
})


def api_root(base_url: str) -> tuple[str, str]:
    """(path prefix of the OpenAI endpoints, query string) for a base URL.

    A base URL without a path (``http://127.0.0.1:4000``) gets ``/v1``; one with a path is used as given
    (``.../v1``, ``.../api/v1``, ``.../v1beta/openai``, an Azure deployment path). A query string
    (``?api-version=...``) is kept and goes after the endpoint path (``endpoint``).
    """
    parts = urlsplit(base_url.strip())
    path = parts.path.rstrip("/") or "/v1"
    return urlunsplit((parts.scheme, parts.netloc, path, "", "")), parts.query


def endpoint(root: str, query: str, path: str) -> str:
    """``<root><path>`` with the base URL's query string at the end."""
    return f"{root}{path}" + (f"?{query}" if query else "")


def message_dict(message: ChatMessage | Mapping[str, Any], deny: frozenset[str] = frozenset()) -> dict[str, Any]:
    """One message in wire shape: ``ChatMessage.to_dict()``, or a copy of a dict, without the denied keys (also
    inside each ``tool_calls`` item, where Gemini puts ``extra_content``)."""
    data = message.to_dict() if isinstance(message, ChatMessage) else dict(message)
    out = {k: v for k, v in data.items() if k not in deny}
    if deny and isinstance(out.get("tool_calls"), list):
        out["tool_calls"] = [{k: v for k, v in tc.items() if k not in deny} if isinstance(tc, Mapping) else tc
                             for tc in out["tool_calls"]]
    return out


def default_deny(api_base: str) -> frozenset[str]:
    """The deny-list for an endpoint when the caller gives none: ``DENY_LISTS["openai"]`` for OpenAI's own API
    host, nothing otherwise."""
    host = (urlsplit(api_base).hostname or "").lower()
    return DENY_LISTS["openai"] if host == "api.openai.com" else DENY_LISTS["openai-compatible"]


def build_payload(request: ChatRequest, default_model: str, stream: bool = False,
                  deny: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Request body for ``POST <root>/chat/completions``. Falsy ``tools``/``tool_choice``/``max_tokens`` and a
    ``None`` temperature are left out; a stream asks for usage in its last chunk (``stream_options``)."""
    payload: dict[str, Any] = {"model": request.model or default_model,
                               "messages": [message_dict(m, deny) for m in request.messages]}
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    payload["stream"] = stream
    if request.tools:
        payload["tools"] = [dict(t) for t in request.tools]
    if request.tool_choice:
        payload["tool_choice"] = request.tool_choice
    if request.max_tokens:
        payload["max_tokens"] = request.max_tokens
    if stream:
        payload["stream_options"] = {"include_usage": True}
    for key, value in request.extra.items():
        payload.setdefault(key, value)  # explicit fields win over extra
    return {k: v for k, v in payload.items() if k not in deny or k in ("model", "messages", "stream")}


def parse_completion(data: Any) -> ChatCompletion:
    """``ChatCompletion`` from a response body. ``ValueError`` when it is not a completion object."""
    if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
        raise ValueError("not a chat completion object (no 'choices' list)")
    return ChatCompletion.from_dict({"id": "", "model": "", "created": 0, **data})


def decode_sse_data(data: str) -> dict[str, Any] | str | None:
    """The data of one event: a JSON object, ``STREAM_DONE``, or None (not JSON, or JSON that is no object)."""
    data = data.strip()
    if data == STREAM_DONE:
        return STREAM_DONE
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_sse_line(line: str) -> dict[str, Any] | str | None:
    """One line of an event stream: the decoded ``data:`` field, or None for blank lines, comments, other fields."""
    if not line.startswith("data:"):
        return None
    return decode_sse_data(line[5:])


def parse_chunk(data: dict[str, Any]) -> ChatCompletionChunk:
    """``ChatCompletionChunk`` from one decoded stream event (unknown fields ignored, usage kept raw)."""
    return ChatCompletionChunk.from_dict(data)


def rejects_stream_options(status: int, body: Any) -> bool:
    """True when a 400 answer complains about ``stream_options`` (some endpoints do not know it)."""
    return status == 400 and isinstance(body, (bytes, bytearray)) and b"stream_options" in body


def without_stream_options(body: bytes) -> bytes:
    """The same request body without ``stream_options`` (the stream then carries no usage)."""
    payload = json.loads(body)
    payload.pop("stream_options", None)
    return json.dumps(payload).encode("utf-8")
