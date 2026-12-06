# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.testing.FakeProvider`` (rexlib design step S6): scripted completions, tool calls and streams."""

from __future__ import annotations

import pytest

from rexlib import ChatCompletion, ChatRequest, Provider, ProviderError, Usage
from rexlib.testing import FakeProvider, chunks_of, reply, tool_call, usage_dict

REQ = ChatRequest(messages=[{"role": "user", "content": "hi"}])


def test_is_a_provider_and_records_requests():
    fake = FakeProvider(["a", "b"])
    assert isinstance(fake, Provider)
    assert fake.complete(REQ).message.content == "a"
    assert fake.complete(REQ).message.content == "b"
    assert fake.requests == [REQ, REQ]


def test_exhausted_script_fails_loudly():
    fake = FakeProvider(["only"])
    fake.complete(REQ)
    with pytest.raises(AssertionError, match="exhausted after 1 calls"):
        fake.complete(REQ)


def test_scripted_exception_is_raised():
    with pytest.raises(ProviderError):
        FakeProvider([ProviderError("x", kind=ProviderError.RATE_LIMIT)]).complete(REQ)


def test_reply_with_tool_calls_and_usage_round_trip():
    usage = Usage(input_tokens=5, output_tokens=2, cache_read_tokens=4, cache_write_tokens=1)
    done = reply(tool_calls=[tool_call("grep", "id9", pattern="x")], usage=usage)
    assert isinstance(done, ChatCompletion)
    assert done.choices[0]["finish_reason"] == "tool_calls"
    assert done.message.tool_calls[0].id == "id9"
    assert done.message.tool_calls[0].function == {"name": "grep", "arguments": '{"pattern": "x"}'}
    assert done.token_usage == usage
    assert usage_dict(Usage(1, 2)) == {"prompt_tokens": 1, "completion_tokens": 2}


def test_stream_splits_text_and_tool_calls():
    done = reply("abcdef", tool_calls=[tool_call("t1"), tool_call("t2")], usage=Usage(1, 1))
    chunks = list(FakeProvider([done], chunk_size=4).stream(REQ))
    assert [c.content for c in chunks[:2]] == ["abcd", "ef"]
    assert [c.tool_calls[0].index for c in chunks[2:4]] == [0, 1]
    assert (chunks[-1].finish_reason, chunks[-1].token_usage) == ("tool_calls", Usage(1, 1))
    assert chunks == chunks_of(done, 4)


def test_stream_records_the_request_at_call_time():
    fake = FakeProvider(["x"])
    stream = fake.stream(REQ)
    assert fake.requests == [REQ]
    assert "".join(c.content or "" for c in stream) == "x"


def test_chunk_list_plays_as_given_and_fails_mid_stream():
    chunks = chunks_of(reply("hello"), 2)
    stream = FakeProvider([[chunks[0], OSError("reset")]]).stream(REQ)
    assert next(stream).content == "he"
    with pytest.raises(OSError, match="reset"):
        next(stream)


def test_complete_folds_a_chunk_list():
    chunks = chunks_of(reply("hi there", tool_calls=[tool_call("t", q=1)], usage=Usage(3, 4)), 3)
    done = FakeProvider([chunks]).complete(REQ)
    assert done.message.content == "hi there"
    assert done.message.tool_calls[0].function == {"name": "t", "arguments": '{"q": 1}'}
    assert done.token_usage == Usage(3, 4) and done.choices[0]["finish_reason"] == "tool_calls"


def test_chunks_of_splits_tool_call_arguments_across_deltas():
    done = reply(tool_calls=[tool_call("t", "id1", query="abcdefgh")])
    chunks = chunks_of(done, 5)
    deltas = [c.delta["tool_calls"][0] for c in chunks if c.delta.get("tool_calls")]
    assert len(deltas) > 2
    assert deltas[0]["id"] == "id1" and deltas[0]["function"]["name"] == "t"
    assert all(set(d) == {"index", "function"} and set(d["function"]) == {"arguments"} for d in deltas[1:])
    assert "".join(d["function"]["arguments"] for d in deltas) == '{"query": "abcdefgh"}'
    assert FakeProvider([chunks]).complete(REQ).message.tool_calls[0].function["arguments"] == '{"query": "abcdefgh"}'


def test_chunks_of_sends_message_level_fields_first():
    done = reply("hi")
    done.choices[0]["message"]["reasoning_content"] = "think"
    assert chunks_of(done)[0].delta == {"reasoning_content": "think"}
