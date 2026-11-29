# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step S4: ``rexlib.wire.openai_chat``, ``ProviderError`` and ``OpenAIChat``.

``OpenAIChat`` runs against a scripted HTTP server on 127.0.0.1 through the built-in stdlib backend (no network).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ai_runtime_rex.core.llm.client import LiteLLMClient
from rexlib import ChatCompletion, ChatMessage, ChatRequest, OpenAIChat, Provider, ProviderError, ToolCall, Usage
from rexlib.providers.errors import kind_for_status, retry_after_seconds
from rexlib.wire import openai_chat as wire

COMPLETION = {"id": "c1", "object": "chat.completion", "created": 7, "model": "m",
              "choices": [{"index": 0, "finish_reason": "stop",
                           "message": {"role": "assistant", "content": "hello", "reasoning_content": "think"}}],
              "usage": {"prompt_tokens": 11, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 5}}}


# --- scripted server ------------------------------------------------------------------------------------------

class Answer:
    def __init__(self, status=200, body=b"", headers=None, lines=None, delay=0.0):
        self.status, self.headers, self.lines, self.delay = status, dict(headers or {}), lines, delay
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")


class Server:
    """ThreadingHTTPServer on 127.0.0.1 answering POSTs from a script; records path, headers and JSON body."""

    def __init__(self):
        self.answers: list[Answer] = []
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                       "body": json.loads(raw)})
                answer = outer.answers.pop(0)
                time.sleep(answer.delay)
                try:
                    self._send(answer)
                except OSError:
                    pass  # the client gave up (timeout tests)

            def _send(self, answer):
                self.send_response(answer.status)
                for key, value in answer.headers.items():
                    self.send_header(key, value)
                if answer.lines is None:
                    self.send_header("Content-Length", str(len(answer.body)))
                    self.end_headers()
                    self.wfile.write(answer.body)
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()  # HTTP/1.0: the body ends when the connection closes
                for line in answer.lines:
                    self.wfile.write(line.encode("utf-8") + b"\n")
                    self.wfile.flush()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    srv = Server()
    yield srv
    srv.close()


def _sse(*events):
    lines = [": keep-alive", "event: message"]
    for event in events:
        lines += ["data: " + json.dumps(event), ""]
    return lines + ["data: [DONE]", ""]


def _chat(server, key="sk-secret", **kw):
    return OpenAIChat(server.url, key, "model-a", **kw)


def _req(text="hi", **kw):
    return ChatRequest([ChatMessage.user(text)], **kw)


# --- wire ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("base, url", [
    ("http://h:4000", "http://h:4000/v1/chat/completions"),
    ("http://h:4000/v1/", "http://h:4000/v1/chat/completions"),
    ("https://h/v1beta/openai", "https://h/v1beta/openai/chat/completions"),
    ("https://h/dep?api-version=2", "https://h/dep/chat/completions?api-version=2"),
])
def test_wire_endpoint(base, url):
    assert wire.endpoint(*wire.api_root(base), "/chat/completions") == url


def test_wire_payload_leaves_out_empty_values_and_keeps_zero_temperature():
    assert wire.build_payload(_req(temperature=0.0, tools=[], max_tokens=0), "d") == {
        "model": "d", "messages": [{"role": "user", "content": "hi"}], "temperature": 0.0, "stream": False}
    assert "temperature" not in wire.build_payload(_req(), "d")
    streamed = wire.build_payload(_req(model="x", max_tokens=5), "d", stream=True)
    assert streamed["model"] == "x" and streamed["max_tokens"] == 5
    assert streamed["stream_options"] == {"include_usage": True}


def test_wire_pass_through_keeps_vendor_fields():
    gemini_call = {"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{}"},
                   "extra_content": {"google": {"thought_signature": "sig"}}}
    raw = {"role": "assistant", "content": None, "tool_calls": [gemini_call], "reasoning_content": "r",
           "reasoning_details": [{"type": "reasoning.text", "text": "t"}]}
    request = ChatRequest([raw], extra={"reasoning_effort": "low", "model": "ignored", "vendor_x": 1})
    payload = wire.build_payload(request, "d")
    assert payload["messages"] == [raw] and payload["messages"][0] is not raw
    assert payload["reasoning_effort"] == "low" and payload["vendor_x"] == 1
    assert payload["model"] == "d"  # explicit fields win over extra


def test_wire_deny_list_drops_named_keys_only():
    raw = {"role": "assistant", "content": "a", "reasoning_content": "r", "reasoning_details": []}
    request = ChatRequest([raw], temperature=0.5, extra={"seed": 1})
    payload = wire.build_payload(request, "d", deny=wire.DENY_LISTS["openai"] | {"temperature", "model"})
    assert payload["messages"] == [{"role": "assistant", "content": "a"}]
    assert "temperature" not in payload and payload["seed"] == 1 and payload["model"] == "d"
    assert wire.DENY_LISTS["openai-compatible"] == frozenset()


def test_wire_parse_completion():
    completion = wire.parse_completion(COMPLETION)
    assert completion.message.content == "hello"
    assert completion.choices[0]["message"]["reasoning_content"] == "think"  # raw dict keeps vendor fields
    assert completion.token_usage == Usage(input_tokens=6, output_tokens=3, cache_read_tokens=5)
    assert wire.parse_completion({"choices": []}).id == ""
    for bad in ([], {"id": "x"}, {"choices": {}}):
        with pytest.raises(ValueError):
            wire.parse_completion(bad)


def test_wire_sse_lines():
    assert wire.parse_sse_line("data: [DONE]") == wire.STREAM_DONE
    assert wire.parse_sse_line('data:{"a": 1}') == {"a": 1}
    for line in ("", ": comment", "event: x", "data: not json", "data: [1, 2]"):
        assert wire.parse_sse_line(line) is None
    chunk = wire.parse_chunk({"id": "s", "choices": [{"delta": {"content": "x"}}], "new_field": 1})
    assert chunk.content == "x"


def test_wire_stream_options_helpers():
    assert wire.rejects_stream_options(400, b"unknown stream_options")
    assert not wire.rejects_stream_options(400, b"other") and not wire.rejects_stream_options(500, b"stream_options")
    body = json.dumps({"stream_options": {}, "model": "m"}).encode()
    assert json.loads(wire.without_stream_options(body)) == {"model": "m"}


# --- errors -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status, kind, retryable", [
    (400, "bad_request", False), (401, "auth", False), (403, "auth", False), (404, "bad_request", False),
    (408, "timeout", True), (422, "bad_request", False), (429, "rate_limit", True), (500, "server", True),
    (503, "server", True), (529, "server", True),
])
def test_error_kinds(status, kind, retryable):
    assert kind_for_status(status) == kind
    assert ProviderError("x", kind=kind).retryable is retryable


def test_retry_after_seconds_and_http_date():
    assert retry_after_seconds("7") == 7.0 and retry_after_seconds(None) is None and retry_after_seconds("x") is None
    assert retry_after_seconds("Thu, 01 Jan 1970 00:01:40 GMT", now=90.0) == 10.0


# --- OpenAIChat on the scripted server ------------------------------------------------------------------------

def test_complete_request_and_answer(server):
    server.answers.append(Answer(body=COMPLETION))
    chat = OpenAIChat(server.url + "/v1?api-version=3", "sk-secret", "model-a")
    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    completion = chat.complete(_req(tools=tools, tool_choice="auto", temperature=0.2))
    assert isinstance(completion, ChatCompletion) and completion.message.content == "hello"
    assert completion.token_usage.cache_read_tokens == 5
    (req,) = server.requests
    assert req["path"] == "/v1/chat/completions?api-version=3"
    assert req["headers"]["authorization"] == "Bearer sk-secret"
    assert req["headers"]["content-type"] == "application/json"
    assert req["body"] == {"model": "model-a", "messages": [{"role": "user", "content": "hi"}], "temperature": 0.2,
                           "stream": False, "tools": tools, "tool_choice": "auto"}
    assert isinstance(chat, Provider) and "sk-secret" not in repr(chat)


def test_key_resolver_is_called_per_request_and_no_key_sends_no_header(server):
    keys = iter(["k1", "k2"])
    server.answers += [Answer(body=COMPLETION), Answer(body=COMPLETION), Answer(body=COMPLETION)]
    chat = OpenAIChat(server.url, lambda: next(keys), "m")
    chat.complete(_req())
    chat.complete(_req())
    _chat(server, key=None).complete(_req())
    assert [r["headers"].get("authorization") for r in server.requests] == ["Bearer k1", "Bearer k2", None]


def test_key_only_over_https_or_loopback():
    with pytest.raises(ValueError, match="plain http"):
        OpenAIChat("http://example.org/v1", "sk", "m")
    with pytest.raises(ValueError, match="http:// or https://"):
        OpenAIChat("ftp://example.org", None, "m")
    OpenAIChat("http://example.org/v1", None, "m")
    OpenAIChat("https://example.org/v1", "sk", "m")
    OpenAIChat("http://localhost:4000", "sk", "m")


@pytest.mark.parametrize("status, kind", [(401, "auth"), (403, "auth"), (400, "bad_request"), (404, "bad_request"),
                                          (408, "timeout"), (500, "server"), (503, "server"), (529, "server")])
def test_http_errors_become_provider_errors(server, status, kind):
    server.answers.append(Answer(status=status, body=b"went   wrong"))
    with pytest.raises(ProviderError) as err:
        _chat(server).complete(_req())
    assert err.value.kind == kind and err.value.status == status
    assert str(err.value) == f"HTTP {status} from {server.url}/v1/chat/completions: went wrong"


def test_rate_limit_carries_retry_after_and_key_is_masked(server):
    server.answers.append(Answer(status=429, headers={"Retry-After": "7"}, body=b"slow down, key sk-secret"))
    with pytest.raises(ProviderError) as err:
        _chat(server).complete(_req())
    assert err.value.retryable and err.value.retry_after == 7.0
    assert "sk-secret" not in str(err.value) and "key ***" in str(err.value)


def test_detail_is_clipped(server):
    server.answers.append(Answer(status=400, body=b"x" * 1000))
    with pytest.raises(ProviderError) as err:
        _chat(server).complete(_req())
    assert len(err.value.detail) == 300


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"id": "x"}'])
def test_unparsable_answer_is_bad_response(server, body):
    server.answers.append(Answer(body=body))
    with pytest.raises(ProviderError) as err:
        _chat(server).complete(_req())
    assert err.value.kind == "bad_response" and not err.value.retryable


def test_connect_refused_is_a_network_error():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens there now
    with pytest.raises(ProviderError) as err:
        OpenAIChat(f"http://127.0.0.1:{port}", "sk", "m", connect_timeout=0.5).complete(_req())
    assert err.value.kind == "network" and err.value.retryable and err.value.status is None


def test_slow_answer_is_a_timeout(server):
    server.answers.append(Answer(body=COMPLETION, delay=1.0))
    with pytest.raises(ProviderError) as err:
        _chat(server, timeout=0.2).complete(_req())
    assert err.value.kind == "timeout" and err.value.retryable


def test_stream_chunks_and_final_usage(server):
    base = {"id": "s", "object": "chat.completion.chunk", "created": 1, "model": "m", "system_fingerprint": "fp"}
    server.answers.append(Answer(lines=_sse(
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "he"}}]},
        {**base, "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "t1", "type": "function",
                                                                     "function": {"name": "f", "arguments": ""}}]},
                              "finish_reason": "tool_calls"}]},
        {**base, "choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}},
    ) + ["data: " + json.dumps({**base, "choices": [{"delta": {"content": "after done"}}]})]))
    chunks = list(_chat(server).stream(_req()))
    assert [c.content for c in chunks] == ["he", None, None]
    assert chunks[1].tool_calls == [ToolCall(id="t1", function={"name": "f", "arguments": ""}, index=0)]
    assert chunks[2].token_usage == Usage(input_tokens=4, output_tokens=2)
    (req,) = server.requests
    assert req["headers"]["accept"] == "text/event-stream"
    assert req["body"]["stream"] is True and req["body"]["stream_options"] == {"include_usage": True}


def test_stream_retries_once_without_stream_options(server):
    server.answers += [Answer(status=400, body=b"unrecognized: stream_options"),
                       Answer(lines=_sse({"choices": [{"delta": {"content": "ok"}}]}))]
    assert [c.content for c in _chat(server).stream(_req())] == ["ok"]
    assert "stream_options" not in server.requests[1]["body"]


def test_stream_http_error_and_error_event(server):
    server.answers += [Answer(status=400, body=b"model not found"),
                       Answer(lines=_sse({"choices": [{"delta": {"content": "a"}}]},
                                         {"error": {"message": "overloaded", "code": 529}}))]
    with pytest.raises(ProviderError) as err:
        list(_chat(server).stream(_req()))
    assert err.value.kind == "bad_request" and len(server.requests) == 1
    got = []
    with pytest.raises(ProviderError) as err:
        for chunk in _chat(server).stream(_req()):
            got.append(chunk.content)
    assert got == ["a"] and err.value.kind == "server" and err.value.status == 529
    assert "overloaded" in str(err.value)


def test_stream_can_be_abandoned(server):
    server.answers.append(Answer(lines=_sse(*[{"choices": [{"delta": {"content": str(i)}}]} for i in range(50)])))
    stream = _chat(server).stream(_req())
    assert next(stream).content == "0"
    stream.close()  # closes the connection; must not hang


def test_pass_through_and_deny_end_to_end(server):
    server.answers += [Answer(body=COMPLETION), Answer(body=COMPLETION)]
    first = _chat(server).complete(_req())
    raw = first.choices[0]["message"]  # the raw assistant message keeps reasoning_content
    request = ChatRequest([ChatMessage.user("q"), raw, ChatMessage.user("again")], extra={"reasoning_effort": "low"})
    _chat(server).complete(request)
    _chat_deny = _chat(server, deny=wire.DENY_LISTS["openai"])
    server.answers.append(Answer(body=COMPLETION))
    _chat_deny.complete(request)
    sent, denied = server.requests[1]["body"], server.requests[2]["body"]
    assert sent["messages"][1]["reasoning_content"] == "think" and sent["reasoning_effort"] == "low"
    assert "reasoning_content" not in denied["messages"][1] and denied["reasoning_effort"] == "low"


# --- other backends and the app client --------------------------------------------------------------------------

class HttpTimeout(Exception):
    """Named like kikolib's timeout: any backend's timeout type maps by name."""


class _Backend:
    def __init__(self, exc):
        self.exc = exc

    def request(self, method, url, headers=None, body=None, timeout=None, stream=False):
        raise self.exc


def test_injected_backend_errors_are_mapped():
    for exc, kind in ((HttpTimeout("slow"), "timeout"), (ConnectionResetError("reset"), "network")):
        with pytest.raises(ProviderError) as err:
            OpenAIChat("https://h/v1", "sk", "m", http_backend=_Backend(exc)).complete(_req())
        assert err.value.kind == kind and isinstance(err.value.__cause__, type(exc))


def test_litellm_client_raises_provider_errors(server):
    server.answers.append(Answer(status=401, body=b"bad key sk-secret"))
    client = LiteLLMClient(server.url, "sk-secret", "m")
    with pytest.raises(ProviderError) as err:
        client.chat_completion([ChatMessage.user("x")])
    assert err.value.kind == "auth" and str(err.value).endswith(": bad key ***")
