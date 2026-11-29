# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""OpenAI-shaped response bodies: chat completion, SSE chunks, tool_calls with fresh ids, usage, errors."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any


def openai_usage(usage: dict[str, Any]) -> dict[str, int]:
    prompt = int(usage.get("input_tokens", 0) or 0) + int(usage.get("cache_read_input_tokens", 0) or 0) \
        + int(usage.get("cache_creation_input_tokens", 0) or 0)
    completion = int(usage.get("output_tokens", 0) or 0)
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def openai_tool_calls(calls: list[tuple[str, dict]]) -> list[dict[str, Any]]:
    """OpenAI tool_calls with fresh gateway ids (ids offered by the model are never used)."""
    return [{"id": "call_" + uuid.uuid4().hex[:24], "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}} for name, args in calls]


def completion_body(text: str | None, model: str, usage: dict[str, Any],
                    tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": "tool_calls" if tool_calls else "stop",
        }],
        "usage": openai_usage(usage),
    }


def sse_events(text: str | None, model: str, tool_calls: list[dict[str, Any]] | None = None,
               usage: dict[str, int] | None = None) -> list[bytes]:
    """SSE chunks rex can parse: role+content chunk, finish chunk, [DONE].

    With tool calls the first chunk also carries every call complete (index, id, type, name and
    the full arguments string) and the finish reason is "tool_calls"; otherwise it is "stop".
    rex ignores unknown chunk fields; these chunks carry only
    id/object/created/model/choices.
    """
    cid = "chatcmpl-" + uuid.uuid4().hex
    created = int(time.time())

    def chunk(delta: dict[str, Any], finish: str | None) -> bytes:
        body = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return b"data: " + json.dumps(body).encode("utf-8") + b"\n\n"

    first: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        first["tool_calls"] = [{"index": i, **call} for i, call in enumerate(tool_calls)]
    events = [
        chunk(first, None),
        chunk({}, "tool_calls" if tool_calls else "stop"),
    ]
    if usage is not None:  # stream_options.include_usage: a last chunk with empty choices
        body = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [], "usage": usage}
        events.append(b"data: " + json.dumps(body).encode("utf-8") + b"\n\n")
    events.append(b"data: [DONE]\n\n")
    return events


def error_body(message: str, err_type: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": err_type, "code": err_type}}
