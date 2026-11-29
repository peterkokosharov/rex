# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of the message classes through both old import paths (rexlib design steps S0 and S2, C9).

Before S2, ``core/llm/messages.py`` and ``core/llm/client.py`` each defined ChatMessage, ToolCall,
ChatCompletionChunk and ChatCompletion. S2 merged them into ``rexlib/messages.py``: both old paths now serve the
same classes. The shared behaviour is pinned through both paths; the former differences are decided as noted in
the last tests (the messages-set helpers and the client-set chunk, which keeps usage and error, won).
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


def test_client_path_has_the_helpers_now():
    """S2: the client path serves the merged class, so from_dict and the helpers exist there too."""
    for name in ("from_dict", "user", "system", "assistant", "tool"):
        assert hasattr(C.ChatMessage, name)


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


def test_merged_chunk_keeps_usage_and_error_and_has_defaults():
    """S2 decision for C9: the client chunk behaviour won (usage is needed for cache tokens)."""
    for mod in (M, C):
        chunk = mod.ChatCompletionChunk.from_dict(CHUNK)
        assert chunk.usage == CHUNK["usage"] and chunk.error == {"message": "e"}
        assert mod.ChatCompletionChunk.from_dict({}) == mod.ChatCompletionChunk(id="", model="", choices=[],
                                                                               created=0)


def test_both_old_paths_serve_the_rexlib_classes():
    from ai_runtime_rex.core import llm
    from rexlib import messages as R

    for name in ("ChatMessage", "ToolCall", "ChatCompletionChunk", "ChatCompletion", "Usage"):
        assert getattr(M, name) is getattr(R, name), name
    for name in ("ChatMessage", "ToolCall", "ChatCompletionChunk", "ChatCompletion"):
        assert getattr(C, name) is getattr(R, name) is getattr(llm, name), name
    assert M.ChatMessage(role="user") == C.ChatMessage(role="user")
