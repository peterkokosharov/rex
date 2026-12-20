# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Streamed chunks folded into one assistant message, and a token estimate for calls that report no usage."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from ..messages import ChatCompletionChunk, Usage
from ..providers.errors import ProviderError

_MESSAGE_KEYS = frozenset({"role", "content", "tool_calls"})


def fold_stream(chunks: Iterable[ChatCompletionChunk], on_token: Callable[[str], None] | None = None
                ) -> tuple[dict[str, Any], str | None, Usage | None, str]:
    """Fold streamed chunks into (assistant message dict, finish reason, usage, model).

    Text goes to ``on_token`` piece by piece. Tool call deltas are joined by ``index`` (arguments concatenated,
    other keys such as vendor signatures kept). Other message-level delta fields (``reasoning_content`` ...) are
    kept: strings are concatenated, other values replace. A chunk with ``error`` raises ``ProviderError``."""
    text: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    extra: dict[str, Any] = {}
    finish, usage, model = None, None, ""
    for chunk in chunks:
        error = stream_error(chunk)
        if error is not None:
            raise error
        model = chunk.model or model
        delta = chunk.delta
        if chunk.content:
            text.append(chunk.content)
            if on_token is not None:
                on_token(chunk.content)
        for position, call in enumerate(delta.get("tool_calls") or ()):
            _merge_call(calls, call, position)
        _merge_extra(extra, delta)
        finish = chunk.finish_reason or finish
        usage = chunk.token_usage or usage
    message: dict[str, Any] = {"role": "assistant", **extra, "content": "".join(text) if text else None}
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return message, finish, usage, model


def stream_error(chunk: ChatCompletionChunk) -> ProviderError | None:
    """The ``ProviderError`` for a chunk that carries ``error`` (with or without choices), else None."""
    if not chunk.error:
        return None
    return ProviderError(f"error in the stream: {chunk.error}", kind=ProviderError.BAD_RESPONSE)


def _merge_extra(extra: dict[str, Any], delta: Mapping[str, Any]) -> None:
    for key, value in delta.items():
        if key in _MESSAGE_KEYS or value is None:
            continue
        old = extra.get(key)
        extra[key] = old + value if isinstance(old, str) and isinstance(value, str) else value


def _merge_call(calls: dict[int, dict[str, Any]], delta: Mapping[str, Any], position: int) -> None:
    index = delta.get("index")
    entry = calls.setdefault(index if isinstance(index, int) else position,
                             {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    for key, value in delta.items():
        if key == "function" and isinstance(value, Mapping):
            fn = entry["function"]
            fn["name"] = fn["name"] or str(value.get("name") or "")
            fn["arguments"] += str(value.get("arguments") or "")
        elif key not in ("index", "function") and value:
            entry[key] = value


def _chars(value: Any) -> int:
    return len(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))


def estimate_usage(prompt: Sequence[Mapping[str, Any]], message: Mapping[str, Any]) -> Usage:
    """Rough usage for a call that reported none: characters / 4 (rounded up) of the prompt messages and of the
    answer's text and tool call arguments. Used only so token and cost limits still hold."""
    answer = _chars(message.get("content") or "") + sum(
        _chars((c.get("function") or {}).get("arguments") or "") for c in message.get("tool_calls") or ())
    return Usage(input_tokens=(_chars(list(prompt)) + 3) // 4, output_tokens=(answer + 3) // 4)
