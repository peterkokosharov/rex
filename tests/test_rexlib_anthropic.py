# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step S5: ``rexlib.wire.anthropic_messages`` and ``AnthropicMessages`` (scripted 127.0.0.1 server).

The request mapping and the stream folding are characterised in ``tests/test_step11_characterisation.py`` (golden
file, unchanged by the move); this file covers what S5 adds: the non-streamed response, cache usage, error kinds,
thinking blocks, tool_choice mapping and the client.
"""

from __future__ import annotations

import json

import pytest
from fakes.http_server import Answer, server  # noqa: F401 - server is a fixture

from ai_runtime_rex.runtime import providers as pv
from rexlib import AnthropicMessages, ChatMessage, ChatRequest, Provider, ProviderError, ToolCall, Usage
from rexlib.wire import anthropic_messages as wire

MESSAGE = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-x", "stop_reason": "tool_use",
           "content": [{"type": "thinking", "thinking": "hmm", "signature": "sig"},
                       {"type": "text", "text": "Let me "}, {"type": "text", "text": "look."},
                       {"type": "tool_use", "id": "toolu_1", "name": "read", "input": {"path": "a"}}],
           "usage": {"input_tokens": 10, "output_tokens": 4, "cache_read_input_tokens": 100,
                     "cache_creation_input_tokens": 20}}


def _events(*objs):
    lines = []
    for obj in objs:
        lines += [f"event: {obj['type']}", "data: " + json.dumps(obj), ""]
    return lines


STREAM = _events(
    {"type": "message_start", "message": {"usage": {"input_tokens": 3, "cache_read_input_tokens": 7}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "f"}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 5}},
    {"type": "message_stop"},
)


# --- wire ------------------------------------------------------------------------------------------------------

def test_app_names_are_the_rexlib_objects():
    assert pv.anthropic_request is wire.build_request and pv._AnthropicStream is wire.AnthropicStream
    assert pv.ProviderError is ProviderError and pv.model_max_tokens is wire.model_max_tokens


def test_parse_message_text_tools_thinking_and_cache_usage():
    completion = wire.parse_message(MESSAGE)
    msg = completion.choices[0]["message"]
    assert completion.id == "msg_1" and completion.model == "claude-x"
    assert completion.choices[0]["finish_reason"] == "tool_calls"
    assert completion.message.content == "Let me look."
    assert completion.message.tool_calls == [ToolCall(id="toolu_1", function={"name": "read",
                                                                              "arguments": '{"path": "a"}'})]
    assert msg["thinking_blocks"] == [MESSAGE["content"][0]]
    assert completion.token_usage == Usage(input_tokens=10, output_tokens=4, cache_read_tokens=100,
                                           cache_write_tokens=20)
    empty = wire.parse_message({"content": [], "stop_reason": "max_tokens"})
    assert empty.message.content is None and empty.choices[0]["finish_reason"] == "length"
    assert empty.usage == {"prompt_tokens": 0, "completion_tokens": 0}
    for bad in ([], {"id": "x"}, {"content": "text"}):
        with pytest.raises(ValueError):
            wire.parse_message(bad)


def test_thinking_blocks_go_back_first():
    raw = wire.parse_message(MESSAGE).choices[0]["message"]
    req = wire.build_request({"model": "m", "messages": [{"role": "user", "content": "q"}, raw]})
    blocks = req["messages"][1]["content"]
    assert [b["type"] for b in blocks] == ["thinking", "text", "tool_use"] and blocks[0]["signature"] == "sig"


@pytest.mark.parametrize("choice, sent", [
    ("none", {"type": "none"}), ("auto", {"type": "auto"}), ("required", {"type": "any"}),
    ({"type": "function", "function": {"name": "f"}}, {"type": "tool", "name": "f"}), (None, None), ("odd", None),
])
def test_tool_choice_mapping(choice, sent):
    tools = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]
    req = wire.build_request({"model": "m", "messages": [], "tools": tools, "tool_choice": choice})
    assert req.get("tool_choice") == sent


def test_stream_usage_with_cache_tokens_and_without():
    chunks = list(wire.events_to_chunks(wire.sse_events(STREAM), "m"))
    assert chunks[-1]["usage"] == {"prompt_tokens": 10, "completion_tokens": 5,
                                   "prompt_tokens_details": {"cached_tokens": 7}, "cache_creation_input_tokens": 0}
    plain = list(wire.events_to_chunks([("message_start", '{"type":"message_start","message":{"usage":'
                                                          '{"input_tokens":3}}}')]))
    assert plain[-1]["usage"] == {"prompt_tokens": 3, "completion_tokens": 0}  # unchanged shape without cache


@pytest.mark.parametrize("etype, kind", [("overloaded_error", "server"), ("api_error", "server"),
                                         ("rate_limit_error", "rate_limit"), ("authentication_error", "auth"),
                                         ("invalid_request_error", "bad_request"), (None, "server")])
def test_stream_error_kinds(etype, kind):
    event = json.dumps({"type": "error", "error": {"type": etype, "message": "boom"}})
    with pytest.raises(ProviderError, match="^anthropic: boom$") as err:
        list(wire.events_to_chunks([("error", event)]))
    assert err.value.kind == kind


def test_sse_events_join_multiline_data():
    assert list(wire.sse_events(["event: a", "data: 1", "data: 2", "", ": c", "data: x"])) == [("a", "1\n2"),
                                                                                             ("", "x")]


def test_chat_body_from_request():
    body = wire.chat_body(ChatRequest([ChatMessage.user("q"), {"role": "assistant", "content": "a"}],
                                      temperature=0.0, max_tokens=5), "dflt")
    assert body == {"model": "dflt", "messages": [{"role": "user", "content": "q"},
                                                  {"role": "assistant", "content": "a"}],
                    "temperature": 0.0, "max_tokens": 5}


# --- client on the scripted server ------------------------------------------------------------------------------

def test_complete_request_headers_and_answer(server):
    server.answers.append(Answer(body=MESSAGE))
    chat = AnthropicMessages(server.url + "/v1/", "sk-ant", "claude-sonnet-x")
    request = ChatRequest([ChatMessage.system("be brief"), ChatMessage.user("hi")],
                          extra={"thinking": {"type": "enabled", "budget_tokens": 1024}, "top_k": 3})
    completion = chat.complete(request)
    assert completion.message.content == "Let me look." and completion.token_usage.cache_read_tokens == 100
    (req,) = server.requests
    assert req["path"] == "/v1/messages"
    assert req["headers"]["x-api-key"] == "sk-ant" and req["headers"]["anthropic-version"] == "2023-06-01"
    assert "authorization" not in req["headers"]
    assert req["body"] == {"model": "claude-sonnet-x", "messages": [{"role": "user", "content": "hi"}],
                           "stream": False, "max_tokens": 32000, "system": "be brief",
                           "thinking": {"type": "enabled", "budget_tokens": 1024}, "top_k": 3}
    assert isinstance(chat, Provider) and "sk-ant" not in repr(chat)


def test_deny_drops_extra_but_never_required_fields(server):
    server.answers.append(Answer(body=MESSAGE))
    chat = AnthropicMessages(server.url, None, "m", deny={"top_k", "max_tokens", "temperature"})
    chat.complete(ChatRequest([ChatMessage.user("x")], temperature=0.5, extra={"top_k": 1, "metadata": {}}))
    body = server.requests[0]["body"]
    assert "top_k" not in body and "temperature" not in body and body["max_tokens"] == 8192
    assert body["metadata"] == {} and "x-api-key" not in server.requests[0]["headers"]


def test_stream_chunks(server):
    server.answers.append(Answer(lines=STREAM))
    chunks = list(AnthropicMessages(server.url, "k", "m").stream(ChatRequest([ChatMessage.user("x")])))
    assert [c.content for c in chunks if c.content] == ["hi"]
    assert chunks[1].tool_calls == [ToolCall(id="t1", function={"name": "f", "arguments": ""}, index=0)]
    assert chunks[-1].finish_reason == "tool_calls"
    assert chunks[-1].token_usage == Usage(input_tokens=3, output_tokens=5, cache_read_tokens=7)
    req = server.requests[0]
    assert req["body"]["stream"] is True and req["headers"]["accept"] == "text/event-stream"


def test_stream_error_event_and_bad_data(server):
    server.answers += [Answer(lines=_events({"type": "error", "error": {"type": "overloaded_error",
                                                                       "message": "Overloaded"}})),
                       Answer(lines=["data: {not json", ""])]
    chat = AnthropicMessages(server.url, "k", "m")
    with pytest.raises(ProviderError) as err:
        list(chat.stream(ChatRequest([ChatMessage.user("x")])))
    assert err.value.kind == "server" and err.value.retryable
    with pytest.raises(ProviderError) as err:
        list(chat.stream(ChatRequest([ChatMessage.user("x")])))
    assert err.value.kind == "bad_response"


@pytest.mark.parametrize("status, kind", [(401, "auth"), (429, "rate_limit"), (400, "bad_request"),
                                          (529, "server")])
def test_http_errors(server, status, kind):
    server.answers.append(Answer(status=status, body=b'{"type":"error","error":{"message":"no, sk-ant"}}'))
    with pytest.raises(ProviderError) as err:
        AnthropicMessages(server.url, "sk-ant", "m").complete(ChatRequest([ChatMessage.user("x")]))
    assert err.value.kind == kind and "sk-ant" not in str(err.value)


def test_unparsable_answer(server):
    server.answers.append(Answer(body={"type": "message"}))
    with pytest.raises(ProviderError) as err:
        AnthropicMessages(server.url, "k", "m").complete(ChatRequest([ChatMessage.user("x")]))
    assert err.value.kind == "bad_response"


def test_key_rule():
    with pytest.raises(ValueError, match="plain http"):
        AnthropicMessages("http://example.org", "k", "m")
    AnthropicMessages("https://api.example.org/v1", "k", "m")
