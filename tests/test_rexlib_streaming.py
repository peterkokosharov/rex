# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step ST1: streaming in the core (``Provider.stream`` for both wires, ``rexlib.wire.sse``, FakeProvider).

The Anthropic transcripts have the shape of the public Messages streaming documentation (event types
``message_start`` with ``message.usage``, ``content_block_*``, ``ping``, ``message_delta`` with
``usage.output_tokens``, ``message_stop``); the OpenAI ones the shape of the public Chat Completions streaming
reference (``chat.completion.chunk`` objects, a last usage-only chunk for ``stream_options.include_usage``,
``data: [DONE]``). Everything runs against the scripted 127.0.0.1 server or ``FakeProvider``: no network.
"""

from __future__ import annotations

import json
import time

import pytest
from fakes.http_server import Answer, RecordingHttp, server  # noqa: F401 - server is a fixture

from rexlib import AnthropicMessages, ChatCompletionChunk, ChatMessage, ChatRequest, LoopHooks, OpenAIChat
from rexlib import ProviderError, RunOptions, RunStatus, Usage, run
from rexlib.providers.http import MAX_LINE_BYTES
from rexlib.testing import FakeProvider, reply
from rexlib.wire import anthropic_messages as anthropic_wire
from rexlib.wire.sse import sse_events

REQUEST = ChatRequest([ChatMessage.user("Hello")])


def _sse(*objs, crlf=False):
    """Event-stream lines for Anthropic event objects (``event:`` + ``data:`` + blank line)."""
    lines = []
    for obj in objs:
        lines += [f"event: {obj['type']}", "data: " + json.dumps(obj), ""]
    return [line.encode() + b"\r\n" for line in lines] if crlf else lines


# The "basic streaming request" transcript of the Anthropic Messages streaming documentation (ids shortened).
DOCS_TRANSCRIPT = (
    {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "content": [],
                                          "model": "claude-x", "stop_reason": None, "stop_sequence": None,
                                          "usage": {"input_tokens": 25, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "ping"},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "!"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
     "usage": {"output_tokens": 15}},
    {"type": "message_stop"},
)


def _openai(*chunks, done=True):
    lines = []
    for chunk in chunks:
        lines += ["data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "model": "gpt-x",
                                         **chunk}), ""]
    return lines + (["data: [DONE]", ""] if done else [])


def _delta(content=None, finish=None, role=None):
    delta = {k: v for k, v in (("role", role), ("content", content)) if v is not None}
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


OPENAI_USAGE = {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}}


# --- Anthropic usage (the "input tokens 0" bug) ------------------------------------------------------------------

def test_docs_transcript_input_from_message_start_output_from_message_delta(server):
    server.answers.append(Answer(lines=_sse(*DOCS_TRANSCRIPT)))
    chunks = list(AnthropicMessages(server.url, "k", "claude-x").stream(REQUEST))
    assert "".join(c.content or "" for c in chunks) == "Hello!"
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].token_usage == Usage(input_tokens=25, output_tokens=15)


def test_docs_transcript_with_crlf_and_cache_tokens(server):
    start = json.loads(json.dumps(DOCS_TRANSCRIPT[0]))
    start["message"]["usage"].update(cache_read_input_tokens=100, cache_creation_input_tokens=20)
    server.answers.append(Answer(lines=_sse(start, *DOCS_TRANSCRIPT[1:], crlf=True)))
    chunks = list(AnthropicMessages(server.url, "k", "claude-x").stream(REQUEST))
    assert chunks[-1].token_usage == Usage(input_tokens=25, output_tokens=15, cache_read_tokens=100,
                                           cache_write_tokens=20)


def test_cumulative_message_delta_usage_and_an_empty_one_never_lower_the_counts():
    events = [("message_start", json.dumps({"type": "message_start", "message": {"usage": {"input_tokens": 0}}})),
              ("message_delta", json.dumps({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                            "usage": {"input_tokens": 40, "cache_read_input_tokens": 5,
                                                      "output_tokens": 7}})),
              ("message_delta", json.dumps({"type": "message_delta", "delta": {}, "usage": {}}))]
    last = list(anthropic_wire.events_to_chunks(events))[-1]
    assert Usage.from_dict(last["usage"]) == Usage(input_tokens=40, output_tokens=7, cache_read_tokens=5)


def test_a_stream_without_usage_reports_none_and_the_loop_estimates(server):
    no_usage = [e for e in DOCS_TRANSCRIPT if e["type"] not in ("message_start", "message_delta")]
    no_usage.insert(-1, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
    server.answers += [Answer(lines=_sse(*no_usage)), Answer(lines=_sse(*no_usage))]
    chat = AnthropicMessages(server.url, "k", "claude-x")
    assert list(chat.stream(REQUEST))[-1].usage is None
    result = run(chat, [ChatMessage.user("Hello")], options=RunOptions(stream=True))
    assert result.text == "Hello!" and result.estimated and result.usage.input_tokens > 0


def test_a_cut_anthropic_stream_is_an_error_not_an_answer(server):
    server.answers.append(Answer(lines=_sse(*DOCS_TRANSCRIPT[:4])))  # connection closes after "Hello"
    seen = []
    with pytest.raises(ProviderError) as err:
        for chunk in AnthropicMessages(server.url, "k", "m").stream(REQUEST):
            seen.append(chunk.content)
    assert seen == ["Hello"] and err.value.kind == "network" and err.value.retryable
    # the pure wire function stays lenient unless asked (the app's adapter characterisation is unchanged)
    events = [("message_start", json.dumps(DOCS_TRANSCRIPT[0]))]
    assert list(anthropic_wire.events_to_chunks(events))[-1]["choices"][0]["finish_reason"] == "stop"


# --- OpenAI usage -------------------------------------------------------------------------------------------------

def test_openai_final_usage_chunk(server):
    server.answers.append(Answer(lines=_openai(_delta("", role="assistant"), _delta("Hi"), _delta(" there"),
                                               _delta(finish="stop"), OPENAI_USAGE)))
    chunks = list(OpenAIChat(server.url, None, "gpt-x").stream(REQUEST))
    assert "".join(c.content or "" for c in chunks) == "Hi there"
    assert chunks[-1].token_usage == Usage(input_tokens=9, output_tokens=2)
    assert server.requests[0]["body"]["stream_options"] == {"include_usage": True}


def test_openai_without_usage_is_estimated_by_the_loop(server):
    server.answers.append(Answer(lines=_openai(_delta("Hi"), _delta(finish="stop"))))
    tokens = []
    result = run(OpenAIChat(server.url, None, "gpt-x"), [ChatMessage.user("Hello")],
                 hooks=LoopHooks(on_token=tokens.append), options=RunOptions(stream=True))
    assert result.text == "Hi" and tokens == ["Hi"]
    assert result.estimated and result.usage.output_tokens >= 1


def test_openai_cut_stream_raises_but_a_finish_reason_without_done_is_complete(server):
    server.answers += [Answer(lines=_openai(_delta("Hi"), done=False)),
                       Answer(lines=_openai(_delta("Hi"), _delta(finish="stop"), done=False))]
    chat = OpenAIChat(server.url, None, "gpt-x")
    with pytest.raises(ProviderError) as err:
        list(chat.stream(REQUEST))
    assert err.value.kind == "network"
    assert [c.content for c in chat.stream(REQUEST)] == ["Hi", None]


def test_openai_multiline_data_and_comments(server):
    body = json.dumps({"choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": "stop"}]}, indent=1)
    lines = [": keep-alive", ""] + ["data: " + part for part in body.split("\n")] + ["", "data: [DONE]", ""]
    server.answers.append(Answer(lines=lines))
    assert [c.content for c in OpenAIChat(server.url, None, "m").stream(REQUEST)] == ["x"]


# --- SSE parsing and limits -----------------------------------------------------------------------------------------

def test_sse_rules():
    lines = [": comment", "event: a ", "data: 1", "data:2", "id: 7", "retry: 10", "", "", "data", "",
             "event: b\rdata:  two spaces\r", "data: y"]
    assert list(sse_events(lines)) == [("a", "1\n2"), ("", ""), ("b", " two spaces\ny")]
    assert list(sse_events(["event: only", ""])) == []  # an event without data is not dispatched


def test_sse_size_limits():
    with pytest.raises(ProviderError, match="event") as err:
        list(sse_events(["data: " + "x" * 50, "data: " + "x" * 50, ""], max_event_bytes=80))
    assert err.value.kind == "bad_response"
    with pytest.raises(ProviderError, match="body"):
        list(sse_events(["data: x", ""] * 20, max_total_bytes=100))


def test_an_event_split_across_reads(server):
    data = json.dumps({"choices": [{"index": 0, "delta": {"content": "split"}, "finish_reason": "stop"}]})
    raw = f"data: {data}\r\n\r\ndata: [DONE]\r\n\r\n".encode()
    server.answers.append(Answer(lines=[raw[:9], 0.05, raw[9:30], 0.05, raw[30:]]))
    assert [c.content for c in OpenAIChat(server.url, None, "m").stream(REQUEST)] == ["split"]


def test_read_timeout_between_chunks(server):
    server.answers.append(Answer(lines=_openai(_delta("Hi"))[:2] + [1.5] + _openai(_delta(finish="stop"))))
    seen = []
    with pytest.raises(ProviderError) as err:
        for chunk in OpenAIChat(server.url, None, "m", timeout=0.3).stream(REQUEST):
            seen.append(chunk.content)
    assert seen == ["Hi"] and err.value.kind == "timeout" and err.value.retryable


def test_line_length_limit(server):
    server.answers.append(Answer(lines=["data: " + "x" * (MAX_LINE_BYTES + 10), ""]))
    with pytest.raises(ProviderError) as err:
        list(OpenAIChat(server.url, None, "m").stream(REQUEST))
    assert err.value.kind == "bad_response"


# --- interruption releases the connection ---------------------------------------------------------------------------

@pytest.mark.parametrize("client", [AnthropicMessages, OpenAIChat])
def test_ctrl_c_while_reading_closes_the_response(server, client):
    lines = _sse(*DOCS_TRANSCRIPT) if client is AnthropicMessages else _openai(_delta("Hi"), _delta(finish="stop"))
    server.answers.append(Answer(lines=lines))
    backend = RecordingHttp(interrupt_after=5)
    with pytest.raises(KeyboardInterrupt):
        list(client(server.url, None, "m", http_backend=backend).stream(REQUEST))
    assert backend.responses[0].closed


def test_an_abandoned_stream_closes_the_response(server):
    server.answers.append(Answer(lines=_sse(*DOCS_TRANSCRIPT)))
    backend = RecordingHttp()
    stream = AnthropicMessages(server.url, None, "m", http_backend=backend).stream(REQUEST)
    assert next(stream).content == "Hello"
    stream.close()
    assert backend.responses[0].closed


# --- FakeProvider ---------------------------------------------------------------------------------------------------

def test_fake_provider_scripts_streams_mid_stream_failures_and_counts_abandoned():
    boom = ProviderError("lost", kind="network")
    partial = ChatCompletionChunk(choices=[{"index": 0, "delta": {"content": "par"}}])
    fake = FakeProvider([reply("abcdefgh", usage=Usage(3, 2)), [partial, boom], "late"], chunk_size=4)
    chunks = list(fake.stream(REQUEST))
    assert [c.content for c in chunks] == ["abcd", "efgh", None]
    assert chunks[-1].token_usage == Usage(3, 2)
    broken = fake.stream(REQUEST)
    assert next(broken).content == "par"
    with pytest.raises(ProviderError):
        next(broken)
    assert fake.abandoned == 0
    late = fake.stream(REQUEST)
    next(late)
    late.close()
    assert fake.abandoned == 1


# --- review fixes (Opus review of ST1-ST3) --------------------------------------------------------------------------

HOSTILE_ANTHROPIC = [
    ("message as a string", {"type": "message_start", "message": "x"}),
    ("delta as a list", {"type": "content_block_delta", "index": 0, "delta": ["text_delta"]}),
    ("block without index", {"type": "content_block_start", "content_block": {"type": "tool_use", "id": "t"}}),
    ("data not an object", [1, 2]),
]


@pytest.mark.parametrize("name, event", HOSTILE_ANTHROPIC, ids=[h[0] for h in HOSTILE_ANTHROPIC])
def test_hostile_anthropic_shapes_are_bad_responses(server, name, event):
    server.answers.append(Answer(lines=["event: x", "data: " + json.dumps(event), ""]))
    with pytest.raises(ProviderError) as err:
        list(AnthropicMessages(server.url, None, "m").stream(REQUEST))
    assert err.value.kind == "bad_response"


def test_anthropic_usage_that_is_no_object_is_ignored(server):
    start = {"type": "message_start", "message": {"usage": "many"}}
    server.answers.append(Answer(lines=_sse(start, *DOCS_TRANSCRIPT[1:])))
    assert list(AnthropicMessages(server.url, None, "m").stream(REQUEST))[-1].token_usage == Usage(output_tokens=15)


HOSTILE_OPENAI = [
    ("usage many", {"choices": [], "usage": "many"}),
    ("delta as a list", {"choices": [{"index": 0, "delta": ["x"]}]}),
    ("choices a string", {"choices": "abc"}),
    ("choice a string (no message object)", {"choices": ["x"]}),
]


@pytest.mark.parametrize("name, event", HOSTILE_OPENAI, ids=[h[0] for h in HOSTILE_OPENAI])
def test_hostile_openai_shapes_are_bad_responses(server, name, event):
    server.answers.append(Answer(lines=["data: " + json.dumps(event), ""]))
    with pytest.raises(ProviderError) as err:
        list(OpenAIChat(server.url, None, "m").stream(REQUEST))
    assert err.value.kind == "bad_response"


def test_openai_tool_call_delta_without_index_is_folded_by_position(server):
    call = {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}
    server.answers.append(Answer(lines=_openai({"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]},
                                               _delta(finish="tool_calls"))))
    result = run(OpenAIChat(server.url, None, "m"), [ChatMessage.user("x")], options=RunOptions(stream=True))
    assert result.messages[1]["tool_calls"][0]["function"]["name"] == "f"


@pytest.mark.parametrize("client", [AnthropicMessages, OpenAIChat])
def test_nul_byte_and_broken_json_are_bad_responses(server, client):
    for body in (b'data: {"choices": [\x00]}\n\n', b'data: {"choices": [{"ind\n\n'):
        server.answers.append(Answer(lines=[body]))
        with pytest.raises(ProviderError) as err:
            list(client(server.url, None, "m").stream(REQUEST))
        assert err.value.kind == "bad_response"


def test_invalid_utf8_in_text_becomes_replacement_characters(server):
    head = b'data: {"choices": [{"index": 0, "delta": {"content": "ok '
    server.answers.append(Answer(lines=[head + b'\xff\xfe"}, "finish_reason": "stop"}]}\n\n', b"data: [DONE]\n\n"]))
    chunks = list(OpenAIChat(server.url, None, "m").stream(REQUEST))
    assert chunks[0].content == "ok ��"


def test_a_cr_only_stream_is_read_incrementally(server):
    first = json.dumps({"choices": [{"index": 0, "delta": {"content": "now"}}]})
    rest = json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    server.answers.append(Answer(lines=[f"data: {first}\r\r".encode(), 1.5,
                                        f"data: {rest}\r\rdata: [DONE]\r\r".encode()]))
    started = time.monotonic()
    stream = OpenAIChat(server.url, None, "m").stream(REQUEST)
    assert next(stream).content == "now" and time.monotonic() - started < 1.2  # before the pause ends
    assert [c.finish_reason for c in stream] == ["stop"]


def test_crlf_split_between_reads_is_one_line_end(server):
    data = json.dumps({"choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": "stop"}]})
    server.answers.append(Answer(lines=[f"data: {data}\r".encode(), 0.05, b"\n\r", 0.05, b"\ndata: [DONE]\r\n\r\n"]))
    assert [c.content for c in OpenAIChat(server.url, None, "m").stream(REQUEST)] == ["x"]


def test_keep_alive_comments_cannot_hold_a_stream_beyond_the_read_timeout(server):
    pings = [": ping", 0.15] * 8
    server.answers.append(Answer(lines=_openai(_delta("Hi"))[:2] + pings + _openai(_delta(finish="stop"))))
    seen = []
    with pytest.raises(ProviderError, match="only keep-alives") as err:
        for chunk in OpenAIChat(server.url, None, "m", timeout=0.5).stream(REQUEST):
            seen.append(chunk.content)
    assert seen == ["Hi"] and err.value.kind == "timeout"


def test_stream_deadline_bounds_the_whole_stream(server):
    lines = []
    for n in range(10):
        lines += _openai(_delta(str(n)), done=False) + [0.1]
    server.answers.append(Answer(lines=lines + _openai(_delta(finish="stop"))))
    seen = []
    with pytest.raises(ProviderError, match="took longer") as err:
        chat = OpenAIChat(server.url, None, "m")
        chat.stream_deadline = 0.35
        for chunk in chat.stream(REQUEST):
            seen.append(chunk.content)
    assert err.value.kind == "timeout" and 2 <= len(seen) < 10


def test_a_direct_stream_broken_after_text_is_counted_estimated(server):
    server.answers.append(Answer(lines=_openai(_delta("x" * 40), done=False)))
    result = run(OpenAIChat(server.url, None, "m"), [ChatMessage.user("y" * 400)],
                 options=RunOptions(stream=True, cost_fn=lambda usage, model: usage.total_tokens / 1e6))
    assert result.status == RunStatus.ERROR and result.error.kind == "network"
    assert result.estimated and result.usage.output_tokens == 10 and result.usage.input_tokens > 100
    assert result.cost_usd == pytest.approx(result.usage.total_tokens / 1e6)


def test_a_direct_stream_failing_before_text_costs_nothing():
    fake = FakeProvider([[ProviderError("reset", kind="network")]])
    result = run(fake, [ChatMessage.user("hi")], options=RunOptions(stream=True))
    assert result.status == RunStatus.ERROR and result.usage == Usage() and not result.estimated
