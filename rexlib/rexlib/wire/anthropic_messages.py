# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""The Anthropic Messages wire as pure functions: OpenAI-shaped chat in, OpenAI-shaped chunks and completions out.

Public source: the Anthropic API reference for ``POST /v1/messages`` (request body, content blocks ``text``,
``tool_use``, ``tool_result``, ``thinking``; the response object; usage with ``cache_read_input_tokens`` and
``cache_creation_input_tokens``; stop reasons; the streaming event types ``message_start``,
``content_block_start``, ``content_block_delta``, ``message_delta``, ``error``; the error types). Moved here from
rex's ``runtime/providers.py`` in rexlib step S5; the request mapping and the stream folding are unchanged.

Internal shape: OpenAI chat messages (``tool_calls`` on assistant messages, ``tool`` role results) and
``chat.completion.chunk`` dicts, so one loop serves both wires. Usage is reported in the OpenAI shape;
cache tokens, when the server reports any, go into ``prompt_tokens`` (which then counts the whole prompt),
``prompt_tokens_details.cached_tokens`` and ``cache_creation_input_tokens`` (see ``rexlib.Usage.from_dict``).
Thinking blocks of a non-streamed answer are kept on the assistant message as ``thinking_blocks`` and sent back
unchanged in the next request (Anthropic requires them with their signature after a tool call).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any

from ..messages import ChatCompletion, ChatMessage
from ..providers.base import ChatRequest
from ..providers.errors import ProviderError
from . import sse

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 8192  # output limit for models not listed below
# Claude Sonnet / Opus write whole files through tool arguments; 8192 cut them off ("Invalid tool arguments").
LARGE_OUTPUT_MODELS = ("sonnet", "opus")
LARGE_MAX_TOKENS = 32000
_FINISH: Mapping[str, str] = MappingProxyType({"tool_use": "tool_calls", "max_tokens": "length"})
_ERROR_KINDS: Mapping[str, str] = MappingProxyType({
    "authentication_error": ProviderError.AUTH, "permission_error": ProviderError.AUTH,
    "rate_limit_error": ProviderError.RATE_LIMIT, "invalid_request_error": ProviderError.BAD_REQUEST,
    "not_found_error": ProviderError.BAD_REQUEST, "request_too_large": ProviderError.BAD_REQUEST,
})
_USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def model_max_tokens(model: str) -> int:
    """Output token limit to ask for when the caller set none."""
    name = (model or "").lower()
    return LARGE_MAX_TOKENS if any(m in name for m in LARGE_OUTPUT_MODELS) else DEFAULT_MAX_TOKENS


def finish_reason(stop: str | None) -> str:
    """OpenAI finish reason for an Anthropic stop reason."""
    return _FINISH.get(stop or "", "stop")


def usage_dict(input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> dict[str, Any]:
    """Anthropic token counts as an OpenAI usage dict (cache fields only when there are cache tokens)."""
    if not (cache_read or cache_write):
        return {"prompt_tokens": input_tokens, "completion_tokens": output_tokens}
    return {"prompt_tokens": input_tokens + cache_read + cache_write, "completion_tokens": output_tokens,
            "prompt_tokens_details": {"cached_tokens": cache_read}, "cache_creation_input_tokens": cache_write}


def _int(value: Any) -> int:
    return int(value or 0)


def _chunk(delta: dict, finish: str | None = None, usage: dict | None = None, model: str = "") -> dict:
    out: dict[str, Any] = {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage:
        out["usage"] = usage
    return out


def _tool_calls_of(body: Mapping[str, Any]) -> list[dict]:
    """OpenAI function tool schemas as plain (name, description, parameters) dicts."""
    out = []
    for t in body.get("tools") or []:
        fn = t.get("function", t)
        out.append({"name": fn["name"], "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}}})
    return out


def _loads(text: Any) -> dict:
    if isinstance(text, dict):
        return text
    try:
        value = json.loads(text or "{}")
        return value if isinstance(value, dict) else {"value": value}
    except json.JSONDecodeError:
        return {}


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return "" if content is None else str(content)


def _assistant_blocks(m: Mapping[str, Any]) -> list[dict]:
    """An OpenAI assistant message as Anthropic content blocks (thinking, text, then tool_use)."""
    blocks: list[dict] = [dict(b) for b in m.get("thinking_blocks") or [] if isinstance(b, Mapping)]
    if _text(m.get("content")):
        blocks.append({"type": "text", "text": _text(m.get("content"))})
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function", {})
        blocks.append({"type": "tool_use", "id": tc.get("id", ""), "name": fn.get("name", ""),
                       "input": _loads(fn.get("arguments"))})
    return blocks


def _anthropic_messages(body: Mapping[str, Any]) -> tuple[list[str], list[dict]]:
    """(system texts, Anthropic messages); consecutive tool results become one user message."""
    system: list[str] = []
    messages: list[dict] = []
    pending: list[dict] = []
    for m in body.get("messages", []):
        role = m.get("role")
        if role == "system":
            system.append(_text(m.get("content")))
            continue
        if role == "tool":
            pending.append({"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                            "content": _text(m.get("content"))})
            continue
        if pending:
            messages.append({"role": "user", "content": pending})
            pending = []
        if role != "assistant":
            messages.append({"role": "user", "content": _text(m.get("content"))})
        elif blocks := _assistant_blocks(m):
            messages.append({"role": "assistant", "content": blocks})
    if pending:
        messages.append({"role": "user", "content": pending})
    return system, messages


def _tool_choice(choice: Any) -> dict | None:
    """Anthropic ``tool_choice`` for an OpenAI one (None: leave it out)."""
    if isinstance(choice, str):
        return {"none": {"type": "none"}, "auto": {"type": "auto"}, "required": {"type": "any"}}.get(choice)
    if isinstance(choice, Mapping) and isinstance(choice.get("function"), Mapping):
        return {"type": "tool", "name": choice["function"].get("name", "")}
    return None


def build_request(body: Mapping[str, Any], default_max_tokens: int | None = None, stream: bool = True) -> dict:
    """Anthropic request for an OpenAI-shaped chat body (``model``, ``messages``, ``tools``, ``tool_choice``,
    ``temperature``, ``max_tokens``; other keys are not looked at). ``max_tokens`` is required by Anthropic:
    body, else ``default_max_tokens``, else ``model_max_tokens``."""
    system, messages = _anthropic_messages(body)
    req: dict[str, Any] = {"model": body["model"], "messages": messages, "stream": stream,
                           "max_tokens": body.get("max_tokens") or default_max_tokens
                           or model_max_tokens(body["model"])}
    if system:
        req["system"] = "\n\n".join(s for s in system if s)
    if body.get("temperature") is not None:
        req["temperature"] = body["temperature"]
    tools = _tool_calls_of(body)
    if tools:
        req["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                        for t in tools]
        if (choice := _tool_choice(body.get("tool_choice"))) is not None:
            req["tool_choice"] = choice
    return req


def chat_body(request: ChatRequest, default_model: str) -> dict[str, Any]:
    """The OpenAI-shaped body ``build_request`` takes, from a ``ChatRequest``."""
    messages = [m.to_dict() if isinstance(m, ChatMessage) else dict(m) for m in request.messages]
    body: dict[str, Any] = {"model": request.model or default_model, "messages": messages}
    for key in ("tools", "tool_choice", "temperature", "max_tokens"):
        value = getattr(request, key)
        if value is not None:
            body[key] = value
    return body


def stream_error(error: Any) -> ProviderError:
    """``ProviderError`` for an ``error`` event (kind from the Anthropic error type; default ``server``)."""
    info = error if isinstance(error, Mapping) else {}
    kind = _ERROR_KINDS.get(str(info.get("type") or ""), ProviderError.SERVER)
    message = str(info.get("message", "stream error"))
    return ProviderError(f"anthropic: {message}", kind=kind, detail=message[:300])


class AnthropicStream:
    """State of one Anthropic event stream turned into OpenAI chunk dicts (tool indexes, usage, stop reason).

    Usage: ``message_start`` carries ``message.usage`` (input and cache tokens, a first output count),
    ``message_delta`` carries ``usage.output_tokens`` and, in newer API versions, cumulative input and cache counts
    too; each field keeps the highest value seen. The last chunk has a ``usage`` only when the stream sent one (a
    stream without usage must not report 0 tokens as if they were counted: the loop and the gateway estimate)."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.tool_index: dict[int, int] = {}
        self.tokens = dict.fromkeys(_USAGE_FIELDS, 0)
        self.has_usage = False
        self.stop: str | None = None
        self.stopped = False  # message_stop seen

    def chunks(self, kind: str, obj: dict) -> Iterator[dict]:
        if kind == "message_start":
            self._usage((obj.get("message") or {}).get("usage"))
        elif kind == "content_block_start":
            yield from self._block_start(obj)
        elif kind == "content_block_delta":
            yield from self._block_delta(obj)
        elif kind == "message_delta":
            self.stop = (obj.get("delta") or {}).get("stop_reason") or self.stop
            self._usage(obj.get("usage"))
        elif kind == "message_stop":
            self.stopped = True
        elif kind == "error":
            raise stream_error(obj.get("error"))

    def _usage(self, usage: Any) -> None:
        if not isinstance(usage, Mapping):
            return
        self.has_usage = True
        for name in _USAGE_FIELDS:
            self.tokens[name] = max(self.tokens[name], _int(usage.get(name)))

    def _block_start(self, obj: dict) -> Iterator[dict]:
        block = obj.get("content_block") or {}
        if block.get("type") == "tool_use":
            n = len(self.tool_index)
            self.tool_index[obj["index"]] = n
            yield _chunk({"tool_calls": [{"index": n, "id": block.get("id", ""), "type": "function",
                                          "function": {"name": block.get("name", ""), "arguments": ""}}]},
                         model=self.model)

    def _block_delta(self, obj: dict) -> Iterator[dict]:
        d = obj.get("delta") or {}
        if d.get("type") == "text_delta":
            yield _chunk({"content": d.get("text", "")}, model=self.model)
        elif d.get("type") == "input_json_delta" and obj.get("index") in self.tool_index:
            yield _chunk({"tool_calls": [{"index": self.tool_index[obj["index"]],
                                          "function": {"arguments": d.get("partial_json", "")}}]}, model=self.model)

    def last(self) -> dict:
        t = self.tokens
        usage = usage_dict(t["input_tokens"], t["output_tokens"], t["cache_read_input_tokens"],
                           t["cache_creation_input_tokens"]) if self.has_usage else None
        return _chunk({}, finish=finish_reason(self.stop), usage=usage, model=self.model)


def events_to_chunks(events: Iterable[tuple[str, str]], model: str = "", *, strict: bool = False) -> Iterator[dict]:
    """OpenAI chunk dicts for (event, data) pairs; the last chunk carries the finish reason and the usage (when
    the stream sent any). ``strict``: a stream that ends with neither ``message_stop`` nor a stop reason was cut
    off (connection lost, proxy gave up) and raises ``ProviderError`` (``network``) instead of looking complete."""
    stream = AnthropicStream(model)
    for event, data in events:
        if not data or data == "[DONE]":
            continue
        obj = json.loads(data)
        if not isinstance(obj, dict):
            raise json.JSONDecodeError("event data is not a JSON object", data, 0)
        yield from stream.chunks(obj.get("type") or event, obj)
    if strict and not (stream.stopped or stream.stop):
        raise ProviderError("anthropic: the stream ended before message_stop (connection cut)",
                            kind=ProviderError.NETWORK)
    yield stream.last()


def sse_events(lines: Iterable[str]) -> Iterator[tuple[str, str]]:
    """(event, data) pairs from decoded event-stream lines (``rexlib.wire.sse.sse_events``: comments skipped,
    multi-line data joined with newlines, size limits)."""
    return sse.sse_events(lines)


def parse_message(data: Any) -> ChatCompletion:
    """``ChatCompletion`` (OpenAI shape) from a non-streamed Messages response. ``ValueError`` when it is none."""
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        raise ValueError("not a Messages response (no 'content' list)")
    texts, calls, thinking = [], [], []
    for block in data["content"]:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "text":
            texts.append(str(block.get("text", "")))
        elif kind == "tool_use":
            calls.append({"id": block.get("id", ""), "type": "function", "function": {
                "name": block.get("name", ""), "arguments": json.dumps(block.get("input") or {})}})
        elif kind in ("thinking", "redacted_thinking"):
            thinking.append(block)
    message: dict[str, Any] = {"role": "assistant", "content": "".join(texts) or None}
    if calls:
        message["tool_calls"] = calls
    if thinking:
        message["thinking_blocks"] = thinking
    u = data.get("usage") or {}
    usage = usage_dict(_int(u.get("input_tokens")), _int(u.get("output_tokens")),
                       _int(u.get("cache_read_input_tokens")), _int(u.get("cache_creation_input_tokens")))
    return ChatCompletion(id=str(data.get("id") or ""), model=str(data.get("model") or ""), created=0, usage=usage,
                          choices=[{"index": 0, "message": message,
                                    "finish_reason": finish_reason(data.get("stop_reason"))}])
