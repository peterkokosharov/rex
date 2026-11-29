# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of both message class sets (rexlib design step S0, issue C9).

``core/llm/messages.py`` and ``core/llm/client.py`` each define ChatMessage, ToolCall, ChatCompletionChunk and
ChatCompletion. Step S2 merges them into ``rexlib/messages.py``; these tests pin what each set does today: wire
round trips, the shared behaviour, and the differences the merge must decide on purpose.
"""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.llm import client as C
from ai_runtime_rex.core.llm import messages as M

SETS = pytest.mark.parametrize("mod", [M, C], ids=["messages", "client"])

WIRE_MESSAGES = [
    {"role": "system", "content": "s"},
    {"role": "user", "content": "u"},
    {"role": "user", "content": ""},
    {"role": "assistant", "content": "a",
     "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{\"x\": 1}"}},
                    {"id": "t2", "type": "function", "function": {"name": "g", "arguments": "{}"}}]},
    {"role": "assistant", "tool_calls": [{"id": "t3", "type": "function", "function": {"name": "h"}}]},
    {"role": "tool", "content": "result", "tool_call_id": "t1"},
]


def _build(mod, data):
    """Build a ChatMessage of either set from wire JSON (the client set has no from_dict)."""
    tcs = data.get("tool_calls")
    return mod.ChatMessage(role=data["role"], content=data.get("content"),
                           tool_calls=[mod.ToolCall.from_dict(t) for t in tcs] if tcs else None,
                           tool_call_id=data.get("tool_call_id"))


@SETS
@pytest.mark.parametrize("wire", WIRE_MESSAGES)
def test_message_wire_round_trip(mod, wire):
    assert _build(mod, wire).to_dict() == wire


@pytest.mark.parametrize("wire", WIRE_MESSAGES)
def test_messages_from_dict_is_the_inverse_of_to_dict(wire):
    msg = M.ChatMessage.from_dict(wire)
    assert msg == _build(M, wire)
    assert msg.to_dict() == wire


def test_messages_from_dict_defaults_and_unknown_keys():
    assert M.ChatMessage.from_dict({}) == M.ChatMessage(role="user")
    assert M.ChatMessage.from_dict({"role": "", "name": "x", "refusal": None, "tool_calls": []}) == \
        M.ChatMessage(role="user")


@SETS
def test_to_dict_drops_empty_values(mod):
    assert mod.ChatMessage(role="assistant", tool_calls=[], tool_call_id="").to_dict() == {"role": "assistant"}
    assert mod.ChatMessage(role="user", content="").to_dict() == {"role": "user", "content": ""}


@SETS
def test_tool_call_from_dict_and_index(mod):
    tc = mod.ToolCall.from_dict({"index": 2, "function": {"arguments": "{"}})
    assert tc == mod.ToolCall(id="", type="function", function={"arguments": "{"}, index=2)
    assert tc.to_dict() == {"id": "", "type": "function", "function": {"arguments": "{"}}  # index never sent
    assert mod.ToolCall.from_dict({"id": None, "type": None, "function": None, "index": "1"}) == \
        mod.ToolCall(id="", type="function", function={}, index=None)


def test_messages_helpers():
    tc = M.ToolCall(id="t", function={"name": "f"})
    assert M.ChatMessage.user("u") == M.ChatMessage(role="user", content="u")
    assert M.ChatMessage.system("s") == M.ChatMessage(role="system", content="s")
    assert M.ChatMessage.assistant("a", [tc]) == M.ChatMessage(role="assistant", content="a", tool_calls=[tc])
    assert M.ChatMessage.tool("t", "r") == M.ChatMessage(role="tool", content="r", tool_call_id="t")


def test_client_set_lacks_the_helpers():
    for name in ("from_dict", "user", "system", "assistant", "tool"):
        assert not hasattr(C.ChatMessage, name)


COMPLETION = {"id": "c", "object": "chat.completion", "created": 3, "model": "m", "system_fingerprint": "fp",
              "choices": [{"index": 0, "finish_reason": "tool_calls",
                           "message": {"role": "assistant", "content": None, "refusal": None,
                                       "tool_calls": [{"id": "t1", "type": "function",
                                                       "function": {"name": "f", "arguments": "{}"}}]}}],
              "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}}


@SETS
def test_completion_from_dict_and_message(mod):
    comp = mod.ChatCompletion.from_dict(COMPLETION)
    assert (comp.id, comp.model, comp.created, comp.object) == ("c", "m", 3, "chat.completion")
    assert comp.usage == COMPLETION["usage"]
    assert comp.message == mod.ChatMessage(role="assistant", content=None,
                                           tool_calls=[mod.ToolCall(id="t1", function={"name": "f",
                                                                                       "arguments": "{}"})])
    assert comp.message.to_dict() == {"role": "assistant", "tool_calls": COMPLETION["choices"][0]["message"][
        "tool_calls"]}


@SETS
def test_completion_without_choices(mod):
    comp = mod.ChatCompletion.from_dict({"id": "c", "model": "m", "created": 0, "choices": []})
    assert comp.message == mod.ChatMessage(role="assistant") and comp.usage is None
    with pytest.raises(TypeError):
        mod.ChatCompletion.from_dict({"id": "c"})  # id, model, choices, created are required in both sets


CHUNK = {"id": "k", "object": "chat.completion.chunk", "created": 1, "model": "m", "service_tier": "x",
         "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 1, "completion_tokens": 1}, "error": {"message": "e"}}


@SETS
def test_chunk_properties(mod):
    chunk = mod.ChatCompletionChunk.from_dict(CHUNK)
    assert (chunk.content, chunk.finish_reason, chunk.tool_calls) == ("hi", "stop", None)
    assert chunk.delta == {"content": "hi"}
    empty = mod.ChatCompletionChunk.from_dict({**CHUNK, "choices": []})
    assert (empty.delta, empty.content, empty.finish_reason, empty.tool_calls) == ({}, None, None, None)


def test_differences_between_the_chunk_classes():
    """C9: the client chunk keeps usage and error and has defaults; the messages chunk drops both and needs all
    four fields. The merge in S2 keeps the client behaviour (usage is needed for cache tokens)."""
    client_chunk = C.ChatCompletionChunk.from_dict(CHUNK)
    assert client_chunk.usage == CHUNK["usage"] and client_chunk.error == {"message": "e"}
    assert C.ChatCompletionChunk.from_dict({}) == C.ChatCompletionChunk(id="", model="", choices=[], created=0)
    messages_chunk = M.ChatCompletionChunk.from_dict(CHUNK)
    assert not hasattr(messages_chunk, "usage") and not hasattr(messages_chunk, "error")
    with pytest.raises(TypeError):
        M.ChatCompletionChunk.from_dict({})


def test_the_two_sets_are_distinct_classes_today():
    assert M.ChatMessage is not C.ChatMessage and M.ToolCall is not C.ToolCall
    assert M.ChatMessage(role="user") != C.ChatMessage(role="user")  # dataclass eq compares the class
    from ai_runtime_rex.core import llm
    assert llm.ChatMessage is M.ChatMessage and llm.ChatCompletion is M.ChatCompletion
