# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of ``LiteLLMClient`` on a fake HTTP backend (rexlib design step S0).

Pins today's request shape (URL, headers, JSON payload), the non-streaming answer (the raw response object, not a
``ChatCompletion``), usage numbers, list_models / context_window probes and the error behaviour. The client moves
to ``rexlib.providers.openai`` in step S4; these tests must stay green through the move (or change on purpose).
No network, no sleeping.
"""

from __future__ import annotations

import json

import pytest

from ai_runtime_rex.core.llm.client import ChatCompletion, ChatCompletionChunk, ChatMessage, LiteLLMClient
from ai_runtime_rex.core.llm.client import ToolCall
from kikolib import retry
from kikolib.http import ConnectError


class FakeResponse:
    def __init__(self, status=200, body=b"", lines=(), headers=None):
        self.status = status
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self._lines = list(lines)
        self.headers = headers or {}
        self.closed = False

    def read(self):
        return self._body

    def json(self):
        return json.loads(self._body)

    def iter_lines(self):
        yield from self._lines

    def close(self):
        self.closed = True


class FakeBackend:
    """Records every request; answers from a script (a response object or an exception per call)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def request(self, method, url, headers=None, body=None, timeout=None, stream=False):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "body": body,
                           "timeout": timeout, "stream": stream})
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _client(*answers, base="http://gw.local:4000", attempts=5):
    backend = FakeBackend(*answers)
    client = LiteLLMClient(base, "sk-test", "model-a", timeout=12.5, http_backend=backend)
    client._retry_policy = retry.RetryPolicy(attempts=attempts, base_delay=0.0, max_delay=0.0, jitter=False)
    return client, backend


COMPLETION = {"id": "c1", "object": "chat.completion", "created": 7, "model": "model-a",
              "choices": [{"index": 0, "finish_reason": "stop",
                           "message": {"role": "assistant", "content": "hello"}}],
              "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14,
                        "prompt_tokens_details": {"cached_tokens": 5}}}


def _sse(*chunks):
    lines = []
    for chunk in chunks:
        lines += ["data: " + json.dumps(chunk), ""]
    return lines + ["data: [DONE]"]


# --- base URL rules --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("base, api_base, url", [
    ("http://gw.local:4000", "http://gw.local:4000/v1", "http://gw.local:4000/v1/chat/completions"),
    ("http://gw.local:4000/", "http://gw.local:4000/v1", "http://gw.local:4000/v1/chat/completions"),
    ("http://gw.local/v1/", "http://gw.local/v1", "http://gw.local/v1/chat/completions"),
    ("https://h/v1beta/openai", "https://h/v1beta/openai", "https://h/v1beta/openai/chat/completions"),
    ("https://h/dep?api-version=2", "https://h/dep", "https://h/dep/chat/completions?api-version=2"),
])
def test_base_url_rules(base, api_base, url):
    client, backend = _client(FakeResponse(body=COMPLETION), base=base)
    assert client.api_base == api_base
    client.chat_completion([ChatMessage(role="user", content="hi")])
    assert backend.calls[0]["url"] == url


def test_base_url_attribute_strips_only_v1():
    assert _client(base="http://h:1/v1")[0].base_url == "http://h:1"
    assert _client(base="https://h/api/v2")[0].base_url == "https://h/api/v2"


# --- request shape ----------------------------------------------------------------------------------------------

def test_non_stream_request_shape():
    client, backend = _client(FakeResponse(body=COMPLETION))
    msgs = [ChatMessage(role="system", content="be brief"), ChatMessage(role="user", content="hi"),
            ChatMessage(role="assistant", content=None,
                        tool_calls=[ToolCall(id="t1", function={"name": "f", "arguments": "{}"}, index=0)]),
            ChatMessage(role="tool", content="ok", tool_call_id="t1")]
    tools = [{"type": "function", "function": {"name": "f", "description": "d", "parameters": {}}}]
    client.chat_completion(msgs, tools=tools, tool_choice="auto", max_tokens=99)
    call = backend.calls[0]
    assert call["method"] == "POST" and call["timeout"] == 12.5 and call["stream"] is False
    assert call["headers"] == {"Authorization": "Bearer sk-test", "Content-Type": "application/json"}
    assert json.loads(call["body"]) == {
        "model": "model-a", "temperature": 0.7, "stream": False, "tools": tools, "tool_choice": "auto",
        "max_tokens": 99,
        "messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"},
                     {"role": "assistant",
                      "tool_calls": [{"id": "t1", "type": "function",
                                      "function": {"name": "f", "arguments": "{}"}}]},
                     {"role": "tool", "content": "ok", "tool_call_id": "t1"}]}


def test_optional_fields_left_out_and_model_override():
    client, backend = _client(FakeResponse(body=COMPLETION))
    client.chat_completion([ChatMessage(role="user", content="x")], model="model-b", temperature=0.0)
    payload = json.loads(backend.calls[0]["body"])
    assert payload == {"model": "model-b", "messages": [{"role": "user", "content": "x"}],
                       "temperature": 0.0, "stream": False}


def test_stream_request_shape():
    client, backend = _client(FakeResponse(lines=_sse()))
    list(client.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    call = backend.calls[0]
    assert call["stream"] is True and call["timeout"] == 12.5
    assert call["headers"]["Accept"] == "text/event-stream"
    payload = json.loads(call["body"])
    assert payload["stream"] is True and payload["stream_options"] == {"include_usage": True}


# --- responses and usage ------------------------------------------------------------------------------------------

def test_non_stream_returns_the_raw_response_and_usage_is_a_plain_dict():
    reply = FakeResponse(body=COMPLETION)
    client, _ = _client(reply)
    resp = client.chat_completion([ChatMessage(role="user", content="hi")])
    assert resp is reply  # callers build the ChatCompletion themselves
    completion = ChatCompletion.from_dict(resp.json())
    assert completion.message == ChatMessage(role="assistant", content="hello")
    assert completion.usage == COMPLETION["usage"]  # cache tokens only inside the nested details dict


def test_stream_yields_chunks_with_usage_and_closes():
    chunk = {"id": "s", "object": "chat.completion.chunk", "created": 1, "model": "model-a"}
    reply = FakeResponse(lines=["", ": keep-alive", "event: x", "data: not json"] + _sse(
        {**chunk, "choices": [{"index": 0, "delta": {"content": "he"}}]},
        {**chunk, "choices": [{"index": 0, "delta": {"content": "y"}, "finish_reason": "stop"}]},
        {**chunk, "choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 1}},
    ) + ["data: " + json.dumps({**chunk, "choices": []})])
    client, _ = _client(reply)
    chunks = list(client.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    assert all(isinstance(c, ChatCompletionChunk) for c in chunks)
    assert [c.content for c in chunks] == ["he", "y", None]  # nothing after [DONE]
    assert chunks[1].finish_reason == "stop"
    assert chunks[2].usage == {"prompt_tokens": 2, "completion_tokens": 1}
    assert reply.closed


def test_stream_tool_call_deltas():
    delta = {"tool_calls": [{"index": 0, "id": "t1", "type": "function",
                             "function": {"name": "f", "arguments": "{\"a\""}}]}
    more = {"tool_calls": [{"index": 0, "function": {"arguments": ": 1}"}}]}
    base = {"id": "s", "created": 1, "model": "m"}
    client, _ = _client(FakeResponse(lines=_sse({**base, "choices": [{"delta": delta}]},
                                                {**base, "choices": [{"delta": more}]})))
    first, second = client.chat_completion([ChatMessage(role="user", content="x")], stream=True)
    assert first.tool_calls == [ToolCall(id="t1", function={"name": "f", "arguments": "{\"a\""}, index=0)]
    assert second.tool_calls == [ToolCall(id="", function={"arguments": ": 1}"}, index=0)]


def test_stream_error_chunk_is_passed_through_as_data():
    client, _ = _client(FakeResponse(lines=_sse({"error": {"message": "overloaded"}})))
    (chunk,) = client.chat_completion([ChatMessage(role="user", content="x")], stream=True)
    assert chunk.error == {"message": "overloaded"} and chunk.choices == [] and chunk.content is None


# --- errors ------------------------------------------------------------------------------------------------------

def test_http_400_raises_with_clipped_detail():
    detail = b"bad   request\n" + b"x" * 400
    client, backend = _client(FakeResponse(status=400, body=detail))
    with pytest.raises(RuntimeError) as err:
        client.chat_completion([ChatMessage(role="user", content="x")])
    text = str(err.value)
    assert text.startswith("HTTP 400 from http://gw.local:4000/v1/chat/completions: bad request x")
    assert len(text) == len("HTTP 400 from http://gw.local:4000/v1/chat/completions: ") + 300
    assert len(backend.calls) == 1  # 400 is not retried


def test_http_401_raises_without_retry():
    client, backend = _client(FakeResponse(status=401, body=b""))
    with pytest.raises(RuntimeError, match=r"^HTTP 401 from http://gw\.local:4000/v1/chat/completions$"):
        client.chat_completion([ChatMessage(role="user", content="x")])
    assert len(backend.calls) == 1


def test_5xx_and_429_are_retried_then_raised():
    answers = [FakeResponse(status=429), FakeResponse(status=503), FakeResponse(status=500, body=b"down")]
    client, backend = _client(*answers, attempts=3)
    with pytest.raises(RuntimeError, match="HTTP 500 from .*: down"):
        client.chat_completion([ChatMessage(role="user", content="x")])
    assert len(backend.calls) == 3
    assert answers[0].closed and answers[1].closed  # retried responses are closed


def test_retry_recovers_after_a_5xx():
    client, backend = _client(FakeResponse(status=502), FakeResponse(body=COMPLETION))
    assert client.chat_completion([ChatMessage(role="user", content="x")]).json() == COMPLETION
    assert len(backend.calls) == 2


def test_connect_error_is_retried_then_reraised():
    client, backend = _client(ConnectError("refused"), ConnectError("refused"), attempts=2)
    with pytest.raises(ConnectError):
        client.chat_completion([ChatMessage(role="user", content="x")])
    assert len(backend.calls) == 2


def test_stream_is_not_retried_and_raises_on_5xx():
    reply = FakeResponse(status=503, body=b"busy")
    client, backend = _client(reply)
    with pytest.raises(RuntimeError, match="HTTP 503 from .*: busy"):
        list(client.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    assert len(backend.calls) == 1 and reply.closed


def test_stream_400_about_stream_options_retries_once_without_them():
    first = FakeResponse(status=400, body=b"unknown field stream_options")
    second = FakeResponse(lines=_sse({"id": "s", "created": 1, "model": "m",
                                      "choices": [{"delta": {"content": "ok"}}]}))
    client, backend = _client(first, second)
    chunks = list(client.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    assert [c.content for c in chunks] == ["ok"]
    assert "stream_options" not in json.loads(backend.calls[1]["body"])
    assert first.closed and second.closed


def test_stream_other_400_raises():
    client, backend = _client(FakeResponse(status=400, body=b"model not found"))
    with pytest.raises(RuntimeError, match="^HTTP 400 from .*: model not found$"):
        list(client.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    assert len(backend.calls) == 1


# --- models and context window --------------------------------------------------------------------------------

def test_list_models_and_its_error():
    client, backend = _client(FakeResponse(body={"data": [{"id": "a"}, {"id": "b"}]}),
                              FakeResponse(status=404))
    assert client.list_models() == [{"id": "a"}, {"id": "b"}]
    assert backend.calls[0]["method"] == "GET" and backend.calls[0]["url"] == "http://gw.local:4000/v1/models"
    with pytest.raises(RuntimeError, match="^Failed to list models: 404$"):
        client.list_models()


def test_context_window_prefers_model_info_and_caches():
    info = {"data": [{"model_name": "model-a", "model_info": {"max_input_tokens": 200000}}]}
    client, backend = _client(FakeResponse(body=info))
    assert client.context_window() == 200000
    assert client.context_window("model-a") == 200000
    assert [c["url"] for c in backend.calls] == ["http://gw.local:4000/model/info"]
    assert backend.calls[0]["timeout"] == 3.0


def test_context_window_small_max_tokens_is_an_output_limit():
    info = {"data": [{"model_name": "model-a", "model_info": {"max_tokens": 8192}}]}
    models = {"data": [{"id": "model-a", "context_length": 131072}]}
    client, backend = _client(FakeResponse(body=info), FakeResponse(body=models))
    assert client.context_window() == 131072
    assert backend.calls[1]["url"] == "http://gw.local:4000/v1/models"


def test_context_window_failure_is_none_and_cached():
    client, backend = _client(ConnectError("down"))
    assert client.context_window("m") is None
    assert client.context_window("m") is None
    assert len(backend.calls) == 1
