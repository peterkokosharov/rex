# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Chat message types in the OpenAI chat-completions shape, plus provider-neutral token usage.

One class set (before rexlib, rex had two copies of these classes with small differences). Construction from
API JSON ignores keys a class does not know: servers add fields over time (``system_fingerprint``,
``service_tier``, ...). ``usage`` stays the raw dict the server sent; ``token_usage`` gives it as a ``Usage``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any


def _known_fields(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    """Keep only the keys of ``data`` that are fields of dataclass ``cls``."""
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


def _count(value: Any) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(number, 0)


@dataclass(frozen=True)
class Usage:
    """Tokens of one model call. ``input_tokens`` excludes cache reads and cache writes, which are counted apart
    (each has its own price)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Usage | None:
        """Usage from an OpenAI Chat (``prompt_tokens``, ``prompt_tokens_details.cached_tokens``; LiteLLM adds
        ``cache_creation_input_tokens``, also counted in ``prompt_tokens``), OpenAI Responses (``input_tokens``,
        ``input_tokens_details.cached_tokens``, counted in ``input_tokens``) or Anthropic (``input_tokens``,
        ``cache_read_input_tokens``, ``cache_creation_input_tokens``, counted apart) usage object."""
        if not isinstance(data, dict):
            return None
        written = _count(data.get("cache_creation_input_tokens"))
        if "prompt_tokens" in data or "completion_tokens" in data:
            cached = _detail(data, "prompt_tokens_details")
            return cls(input_tokens=max(_count(data.get("prompt_tokens")) - cached - written, 0),
                       output_tokens=_count(data.get("completion_tokens")), cache_read_tokens=cached,
                       cache_write_tokens=written)
        cached = _detail(data, "input_tokens_details")
        return cls(input_tokens=max(_count(data.get("input_tokens")) - cached, 0),
                   output_tokens=_count(data.get("output_tokens")),
                   cache_read_tokens=_count(data.get("cache_read_input_tokens")) + cached, cache_write_tokens=written)


def _detail(data: dict[str, Any], key: str) -> int:
    """``data[key]["cached_tokens"]`` as a count (0 when missing or not a dict)."""
    details = data.get(key)
    return _count(details.get("cached_tokens")) if isinstance(details, dict) else 0


@dataclass
class ToolCall:
    id: str
    type: str = "function"
    function: dict[str, Any] = field(default_factory=dict)
    # Position of the call in a streamed response. Only set on stream deltas;
    # continuation deltas carry the index but no id. Never sent to the API.
    index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "function": self.function}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolCall:
        index = data.get("index")
        return cls(
            id=data.get("id") or "",
            type=data.get("type") or "function",
            function=data.get("function") or {},
            index=index if isinstance(index, int) else None,
        )


@dataclass
class ChatMessage:
    role: str
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role}
        if self.content is not None:
            d["content"] = self.content
        if self.tool_calls:
            d["tool_calls"] = [tc.to_dict() for tc in self.tool_calls]
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatMessage:
        """Inverse of ``to_dict``; unknown keys are ignored."""
        tcs = data.get("tool_calls")
        return cls(
            role=data.get("role") or "user",
            content=data.get("content"),
            tool_calls=[ToolCall.from_dict(tc) for tc in tcs] if tcs else None,
            tool_call_id=data.get("tool_call_id"),
        )

    @classmethod
    def user(cls, content: str) -> ChatMessage:
        return cls(role="user", content=content)

    @classmethod
    def assistant(cls, content: str | None = None, tool_calls: list[ToolCall] | None = None) -> ChatMessage:
        return cls(role="assistant", content=content, tool_calls=tool_calls)

    @classmethod
    def system(cls, content: str) -> ChatMessage:
        return cls(role="system", content=content)

    @classmethod
    def tool(cls, tool_call_id: str, content: str) -> ChatMessage:
        return cls(role="tool", content=content, tool_call_id=tool_call_id)


@dataclass
class ChatCompletionChunk:
    """One streamed delta. Every field has a default: an error-only or usage-only chunk is still a chunk."""

    id: str = ""
    model: str = ""
    choices: list[dict[str, Any]] = field(default_factory=list)
    created: int = 0
    object: str = "chat.completion.chunk"
    error: Any = None
    usage: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatCompletionChunk:
        """Build from API JSON, ignoring fields this class does not know. ``ValueError`` for a shape no server
        sends: ``choices`` not a list of objects, a ``delta`` that is not an object, ``usage`` not an object."""
        if not isinstance(data, dict):
            raise ValueError("a stream chunk must be a JSON object")
        choices = data.get("choices") or []
        if not isinstance(choices, list) or not all(isinstance(c, dict) for c in choices):
            raise ValueError("chunk 'choices' must be a list of objects")
        if not all(isinstance(c.get("delta") or {}, dict) for c in choices):
            raise ValueError("chunk 'delta' must be an object")
        if data.get("usage") is not None and not isinstance(data["usage"], dict):
            raise ValueError("chunk 'usage' must be an object")
        return cls(**_known_fields(cls, data))

    @property
    def delta(self) -> dict[str, Any]:
        delta: dict[str, Any] = self.choices[0].get("delta", {}) if self.choices else {}
        return delta

    @property
    def content(self) -> str | None:
        return self.delta.get("content")

    @property
    def tool_calls(self) -> list[ToolCall] | None:
        tcs = self.delta.get("tool_calls")
        if tcs:
            return [ToolCall.from_dict(tc) for tc in tcs]
        return None

    @property
    def finish_reason(self) -> str | None:
        return self.choices[0].get("finish_reason") if self.choices else None

    @property
    def token_usage(self) -> Usage | None:
        return Usage.from_dict(self.usage)


@dataclass
class ChatCompletion:
    id: str
    model: str
    choices: list[dict[str, Any]]
    created: int
    object: str = "chat.completion"
    usage: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatCompletion:
        """Build from API JSON, ignoring fields this class does not know."""
        return cls(**_known_fields(cls, data))

    @property
    def message(self) -> ChatMessage:
        choice = self.choices[0] if self.choices else {}
        msg_data = choice.get("message", {})
        tool_calls = None
        if msg_data.get("tool_calls"):
            tool_calls = [ToolCall.from_dict(tc) for tc in msg_data["tool_calls"]]
        return ChatMessage(
            role=msg_data.get("role", "assistant"),
            content=msg_data.get("content"),
            tool_calls=tool_calls,
        )

    @property
    def token_usage(self) -> Usage | None:
        return Usage.from_dict(self.usage)
