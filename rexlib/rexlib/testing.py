# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Test doubles: ``FakeProvider`` answers from a script, ``FakeClock`` stands still until moved; no network.

    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=2)]), "3"])
    result = rexlib.run(fake, [ChatMessage.user("1+2?")], [add_tool])
    assert fake.requests[1].messages[-1]["content"] == "3"

Script items, one per model call: a ``str`` (a text answer), a ``ChatCompletion`` (``reply(...)`` builds one),
an exception (raised by the call), or a list of ``ChatCompletionChunk`` objects and exceptions (a stream given
chunk by chunk; an exception in it is raised at that point, as a mid-stream failure). ``stream()`` turns a text
or ``ChatCompletion`` item into chunks with ``chunks_of`` (text and tool call arguments split into ``chunk_size``
pieces, a last chunk with the finish reason and usage); ``complete()`` folds a chunk list into one completion.
Every request is kept in ``requests``. A call after the end of the script raises ``AssertionError``. ``abandoned``
counts the streams closed by their consumer before their last chunk (an interrupted or abandoned stream must be
closed: that is what releases a real connection).

``FakeClock(now)`` is a callable returning ``now`` (POSIX seconds) until ``advance(seconds)`` or ``set(now)``
moves it: pass it wherever rexlib takes a ``clock`` (``RunOptions``, ``GatewayOptions``, ``SqliteStorage``).
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Union

from .messages import ChatCompletion, ChatCompletionChunk, Usage
from .providers.base import ChatRequest

ScriptItem = Union[str, ChatCompletion, BaseException, Sequence[Union[ChatCompletionChunk, BaseException]]]


def usage_dict(usage: Usage | Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A ``Usage`` as an OpenAI usage dict (``Usage.from_dict`` gives it back); a dict is copied."""
    if usage is None or isinstance(usage, Mapping):
        return None if usage is None else dict(usage)
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    out: dict[str, Any] = {"prompt_tokens": prompt, "completion_tokens": usage.output_tokens}
    if usage.cache_read_tokens or usage.cache_write_tokens:
        out["prompt_tokens_details"] = {"cached_tokens": usage.cache_read_tokens}
        out["cache_creation_input_tokens"] = usage.cache_write_tokens
    return out


def tool_call(name: str, call_id: str | None = None, /, **arguments: Any) -> dict[str, Any]:
    """A tool call in the OpenAI shape; ``call_id`` defaults to ``call_<name>``."""
    return {"id": call_id or f"call_{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def reply(text: str | None = None, *, tool_calls: Sequence[Mapping[str, Any]] = (),
          usage: Usage | Mapping[str, Any] | None = None, finish_reason: str | None = None,
          model: str = "fake-model") -> ChatCompletion:
    """A scripted completion. ``finish_reason`` defaults to "tool_calls" with tool calls, else "stop"."""
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = [dict(tc) for tc in tool_calls]
    finish = finish_reason or ("tool_calls" if tool_calls else "stop")
    return ChatCompletion(id="fake", model=model, created=0, usage=usage_dict(usage),
                          choices=[{"index": 0, "message": message, "finish_reason": finish}])


def chunks_of(completion: ChatCompletion, chunk_size: int = 4) -> list[ChatCompletionChunk]:
    """``completion`` as a stream: other message fields (``reasoning_content`` ...) first, text pieces, each tool
    call as indexed deltas with its arguments split into ``chunk_size`` pieces (id and name only in the first),
    then a last chunk with the finish reason and the usage."""
    size = max(chunk_size, 1)
    choice = completion.choices[0] if completion.choices else {}
    message = choice.get("message") or {}
    model = completion.model
    extra = {k: v for k, v in message.items() if k not in ("role", "content", "tool_calls")}
    out = [_chunk(model, extra)] if extra else []
    text = message.get("content") or ""
    out += [_chunk(model, {"content": text[i:i + size]}) for i in range(0, len(text), size)]
    for index, call in enumerate(message.get("tool_calls") or ()):
        fn = call.get("function") or {}
        args = str(fn.get("arguments") or "")
        pieces = [args[i:i + size] for i in range(0, len(args), size)] or [""]
        first = {**call, "index": index, "function": {**fn, "arguments": pieces[0]}}
        out.append(_chunk(model, {"tool_calls": [first]}))
        out += [_chunk(model, {"tool_calls": [{"index": index, "function": {"arguments": p}}]}) for p in pieces[1:]]
    out.append(_chunk(model, {}, choice.get("finish_reason") or "stop", completion.usage))
    return out


def _chunk(model: str, delta: dict[str, Any], finish: str | None = None,
           usage: dict[str, Any] | None = None) -> ChatCompletionChunk:
    return ChatCompletionChunk(id="fake", model=model, usage=usage,
                               choices=[{"index": 0, "delta": delta, "finish_reason": finish}])


class FakeProvider:
    """A ``Provider`` that plays a script (see the module docstring)."""

    def __init__(self, script: Sequence[ScriptItem], *, chunk_size: int = 4) -> None:
        self.script: list[ScriptItem] = list(script)
        self.requests: list[ChatRequest] = []
        self.chunk_size = chunk_size
        self.abandoned = 0

    def _next(self, request: ChatRequest) -> ScriptItem:
        self.requests.append(request)
        if not self.script:
            raise AssertionError(f"FakeProvider: script exhausted after {len(self.requests) - 1} calls")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return reply(item) if isinstance(item, str) else item

    def complete(self, request: ChatRequest) -> ChatCompletion:
        item = self._next(request)
        if isinstance(item, ChatCompletion):
            return item
        return _fold(list(self._play(item)))

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        item = self._next(request)  # taken (and recorded) at call time, like a request sent
        chunks = chunks_of(item, self.chunk_size) if isinstance(item, ChatCompletion) else item
        return self._play(chunks)

    def _play(self, chunks: Any) -> Iterator[ChatCompletionChunk]:
        done = False
        try:
            for chunk in chunks:
                if isinstance(chunk, BaseException):
                    done = True  # a scripted failure ends the stream; it is not abandoned
                    raise chunk
                yield chunk
            done = True
        finally:
            if not done:
                self.abandoned += 1


def _fold(chunks: list[ChatCompletionChunk]) -> ChatCompletion:
    from .loop.stream import fold_stream  # local: testing must not load the loop for a plain complete()

    message, finish, _, model = fold_stream(chunks)
    usage = next((c.usage for c in reversed(chunks) if c.usage), None)
    return ChatCompletion(id="fake", model=model or "fake-model", created=0, usage=usage,
                          choices=[{"index": 0, "message": message, "finish_reason": finish or "stop"}])


class FakeClock:
    """A clock for tests: ``clock()`` returns ``now`` until ``advance`` or ``set`` moves it."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def set(self, now: float) -> None:
        self.now = float(now)
