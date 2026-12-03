# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib S3/S4 review fixes 1-7, for ``OpenAIChat`` and ``AnthropicMessages`` where they share the code path.

1 loopback check, 2 credentials redacted from URLs in errors and ``repr``, 3 ``Retry-After`` hardening, 4 error
kinds of in-stream error codes and the ``tls`` kind, 5 the key resolved once per request, 6 the 1 MiB line cap,
7 the automatic deny-list for api.openai.com (also inside ``tool_calls``) and credential-like ``extra`` keys.
"""

from __future__ import annotations

import json
import ssl

import pytest
from fakes.http_server import Answer, server  # noqa: F401 - server is a fixture

from rexlib import AnthropicMessages, ChatMessage, ChatRequest, OpenAIChat, ProviderError
from rexlib.providers import errors
from rexlib.providers.http import MAX_LINE_BYTES
from rexlib.providers.transport import is_loopback
from rexlib.wire import openai_chat as wire

CLIENTS = [OpenAIChat, AnthropicMessages]
COMPLETION = {"id": "c1", "model": "m", "choices": [{"index": 0, "finish_reason": "stop",
                                                     "message": {"role": "assistant", "content": "ok"}}]}
MESSAGE = {"id": "msg", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
           "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}
OK_BODY = {OpenAIChat: COMPLETION, AnthropicMessages: MESSAGE}


def _req(**kw):
    return ChatRequest([ChatMessage.user("hi")], **kw)


def _ok_stream(cls):
    if cls is OpenAIChat:
        return ["data: " + json.dumps({"choices": [{"delta": {"content": "ok"}}]}), "", "data: [DONE]", ""]
    return ["event: message_stop", 'data: {"type": "message_stop"}', ""]


class _Backend:
    """An injected HTTP backend that raises ``exc`` or records the request and answers 200 with ``body``."""

    def __init__(self, exc=None, body=None):
        self.exc, self.body, self.sent = exc, body, []

    def request(self, method, url, headers=None, body=None, timeout=None, stream=False):
        if self.exc is not None:
            raise self.exc
        self.sent.append({"url": url, "headers": headers, "body": json.loads(body)})
        return _Resp(json.dumps(self.body).encode())


class _Resp:
    status = 200

    def __init__(self, raw):
        self.raw = raw

    def read(self):
        return self.raw

    def close(self):
        pass


# --- 1 loopback ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("host, loop", [
    ("localhost", True), ("LOCALHOST", True), ("127.0.0.1", True), ("127.0.0.2", True), ("127.255.1.9", True),
    ("::1", True), ("127.evil.example", False), ("evil.localhost", False), ("localhost.evil.example", False),
    ("::ffff:127.0.0.1", True), ("::ffff:8.8.8.8", False),
    ("128.0.0.1", False), ("::2", False), ("", False), ("example.org", False),
])
def test_is_loopback(host, loop):
    assert is_loopback(host) is loop


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("url", ["http://127.evil.example:4000", "http://evil.localhost:4000",
                                 "http://localhost.evil.example", "http://user:pw@example.org/v1",
                                 "http://example.org/v1?key=abc"])
def test_credentials_refused_over_plain_http_to_lookalikes(cls, url):
    key = None if "pw@" in url or "key=" in url else "sk"
    with pytest.raises(ValueError, match="plain http") as err:
        cls(url, key, "m")
    assert "pw" not in str(err.value) and "abc" not in str(err.value)


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("url", ["http://[::1]:4000", "http://127.0.0.2:4000", "http://localhost:4000",
                                 "http://LocalHost:4000"])
def test_credentials_allowed_to_real_loopback(cls, url):
    cls(url, "sk", "m")


def test_scheme_error_hides_credentials():
    with pytest.raises(ValueError, match="http:// or https://") as err:
        OpenAIChat("ftp://u:hunter2@h/?token=abc", None, "m")
    assert "hunter2" not in str(err.value) and "abc" not in str(err.value)


# --- 2 redacted URLs ----------------------------------------------------------------------------------------------

def test_display_url_and_url_secrets():
    url = "https://user:pw@h:8443/v1?api-version=2&key=k1&access_token=t1&sig=s1"
    assert errors.display_url(url) == "https://h:8443/v1?api-version=2&key=***&access_token=***&sig=***"
    assert sorted(errors.url_secrets(url)) == ["k1", "pw", "s1", "t1", "user"]
    assert errors.display_url("http://h/v1") == "http://h/v1" and errors.url_secrets("http://h/v1") == []


@pytest.mark.parametrize("cls", CLIENTS)
def test_repr_hides_url_credentials(cls):
    text = repr(cls("https://user:hunter2@h.example/v1", "sk-key", "m"))
    assert "hunter2" not in text and "user" not in text and "sk-key" not in text and "h.example" in text
    assert "s3cr3t" not in repr(OpenAIChat("https://h.example/v1?key=s3cr3t", None, "m"))


def test_error_message_masks_query_secret_in_url_and_echo(server):
    server.answers.append(Answer(status=400, body=b"bad key=s3cr3t, also sk-x"))
    chat = OpenAIChat(server.url + "/v1?api-version=1&key=s3cr3t", "sk-x", "m")
    with pytest.raises(ProviderError) as err:
        chat.complete(_req())
    text = str(err.value)
    assert "s3cr3t" not in text and "sk-x" not in text and "key=***" in text and "api-version=1" in text
    assert "s3cr3t" not in err.value.detail


@pytest.mark.parametrize("cls", CLIENTS)
def test_error_message_hides_user_info(cls, server):
    server.answers.append(Answer(status=500, body=b"echo hunter2"))
    chat = cls(server.url.replace("http://", "http://bob:hunter2@"), None, "m")
    with pytest.raises(ProviderError) as err:
        chat.complete(_req())
    assert "hunter2" not in str(err.value) and "bob" not in str(err.value) and err.value.kind == "server"


@pytest.mark.parametrize("cls", CLIENTS)
def test_transport_error_hides_url_credentials(cls):
    backend = _Backend(ConnectionResetError("reset by https://h.example/v1?token=tt9"))
    chat = cls("https://h.example/v1?token=tt9", "sk", "m", http_backend=backend)
    with pytest.raises(ProviderError) as err:
        chat.complete(_req())
    assert "tt9" not in str(err.value) and err.value.kind == "network"


# --- 3 Retry-After ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, seconds", [
    ("nan", None), ("NaN", None), ("inf", None), ("-inf", None), ("1e400", None), ("", None), ("soon", None),
    ("1e9", 3600.0), ("3601", 3600.0), ("-5", 0.0), (" 2.5 ", 2.5),
    ("Thu, 01 Jan 1970 00:01:40 GMT", 10.0), ("Thu, 01 Jan 1970 00:01:40 -0000", 10.0),
    ("Thu, 01 Jan 1970 00:00:00 GMT", 0.0), ("Fri, 01 Jan 2100 00:00:00 GMT", 3600.0),
])
def test_retry_after_is_finite_and_capped(value, seconds):
    assert errors.retry_after_seconds(value, now=90.0) == seconds


def test_retry_after_naive_date_is_utc():
    assert errors.retry_after_seconds("01 Jan 1970 00:01:40", now=90.0) == 10.0


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("status, header, expect", [(503, "5", 5.0), (429, "inf", None), (429, "99999", 3600.0),
                                                    (500, "5", None)])
def test_retry_after_end_to_end(cls, server, status, header, expect):
    server.answers.append(Answer(status=status, headers={"Retry-After": header}, body=b"busy"))
    with pytest.raises(ProviderError) as err:
        cls(server.url, "sk", "m").complete(_req())
    assert err.value.retry_after == expect and err.value.retryable


# --- 4 in-stream error codes and TLS ------------------------------------------------------------------------------

@pytest.mark.parametrize("code, etype, kind", [
    ("rate_limit_exceeded", None, "rate_limit"), ("invalid_api_key", None, "auth"),
    ("insufficient_quota", None, "auth"), ("context_length_exceeded", None, "bad_request"),
    (None, "invalid_request_error", "bad_request"), ("RATE_LIMIT_EXCEEDED", None, "rate_limit"),
    (429, None, "rate_limit"), (True, None, "server"), ("something_new", None, "server"), (None, None, "server"),
    ("unknown", "overloaded_error", "server"), (400.0, None, "server"),
])
def test_kind_for_error(code, etype, kind):
    assert errors.kind_for_error(code, etype) == kind


@pytest.mark.parametrize("error, kind, status", [
    ({"message": "slow down", "code": "rate_limit_exceeded"}, "rate_limit", None),
    ({"message": "bad key", "type": "invalid_request_error", "code": "invalid_api_key"}, "auth", None),
    ({"message": "x", "code": True}, "server", None),
    ({"message": "x", "code": 401}, "auth", 401),
    ("plain text error", "server", None),
])
def test_openai_stream_error_string_codes(server, error, kind, status):
    server.answers.append(Answer(lines=["data: " + json.dumps({"error": error}), ""]))
    with pytest.raises(ProviderError) as err:
        list(OpenAIChat(server.url, "sk", "m").stream(_req()))
    assert err.value.kind == kind and err.value.status == status


class TLSVerifyError(Exception):
    """Named like kikolib's certificate failure."""


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize("exc", [ssl.SSLCertVerificationError(1, "certificate verify failed"),
                                 TLSVerifyError("self-signed")])
def test_tls_failure_is_its_own_kind(cls, exc):
    with pytest.raises(ProviderError) as err:
        cls("https://h.example/v1", "sk", "m", http_backend=_Backend(exc)).complete(_req())
    assert err.value.kind == "tls" and not err.value.retryable and err.value.__cause__ is exc


def test_provider_error_from_a_backend_passes_unchanged():
    original = ProviderError("own", kind="server")
    assert errors.transport_error(original, "https://h") is original


# --- 5 key resolved once per request ------------------------------------------------------------------------------

class _Keys:
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return f"key-{self.calls}"


@pytest.mark.parametrize("cls", CLIENTS)
def test_key_resolved_once_per_complete_and_stream(cls, server):
    keys = _Keys()
    chat = cls(server.url, keys, "m")
    server.answers += [Answer(body=OK_BODY[cls]), Answer(lines=_ok_stream(cls))]
    chat.complete(_req())
    list(chat.stream(_req()))
    assert keys.calls == 2


def test_key_resolved_once_across_stream_options_retry(server):
    keys = _Keys()
    server.answers += [Answer(status=400, body=b"unknown field stream_options"), Answer(lines=_ok_stream(OpenAIChat))]
    list(OpenAIChat(server.url, keys, "m").stream(_req()))
    assert keys.calls == 1
    assert [r["headers"]["authorization"] for r in server.requests] == ["Bearer key-1", "Bearer key-1"]


@pytest.mark.parametrize("cls", CLIENTS)
def test_the_sent_key_is_the_masked_key(cls, server):
    keys = _Keys()
    server.answers.append(Answer(status=401, body=b"rejected key-1 (key-2 would be next)"))
    with pytest.raises(ProviderError) as err:
        cls(server.url, keys, "m").complete(_req())
    assert keys.calls == 1 and "key-1" not in str(err.value) and "key-2" in str(err.value)


@pytest.mark.parametrize("cls", CLIENTS)
def test_failing_resolver_is_auth_and_sends_nothing(cls, server):
    def broken():
        raise OSError("keystore locked: secret-path")

    with pytest.raises(ProviderError) as err:
        cls(server.url, broken, "m").complete(_req())
    assert err.value.kind == "auth" and "secret-path" not in str(err.value) and server.requests == []
    assert isinstance(err.value.__cause__, OSError)


# --- 6 1 MiB line cap ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cls", CLIENTS)
def test_overlong_stream_line_is_bad_response(cls, server):
    server.answers.append(Answer(lines=["data: " + "x" * MAX_LINE_BYTES, ""]))
    with pytest.raises(ProviderError) as err:
        list(cls(server.url, "sk", "m").stream(_req()))
    assert err.value.kind == "bad_response" and "longer than" in str(err.value)


def test_line_just_under_the_cap_passes(server):
    content = "y" * (MAX_LINE_BYTES - 200)
    event = "data: " + json.dumps({"choices": [{"delta": {"content": content}}]})
    assert len(event.encode()) < MAX_LINE_BYTES
    server.answers.append(Answer(lines=[event, "", "data: [DONE]", ""]))
    assert [c.content for c in OpenAIChat(server.url, "sk", "m").stream(_req())] == [content]


# --- 7 deny-list, tool_calls, credential-like extra ---------------------------------------------------------------

def test_default_deny_by_host():
    assert OpenAIChat("https://api.openai.com/v1", "sk", "m").deny == wire.DENY_LISTS["openai"]
    assert OpenAIChat("https://API.OpenAI.com", "sk", "m").deny == wire.DENY_LISTS["openai"]
    assert OpenAIChat("https://api.openai.com.evil.example/v1", "sk", "m").deny == frozenset()
    assert OpenAIChat("https://openrouter.example/api/v1", "sk", "m").deny == frozenset()
    assert OpenAIChat("https://api.openai.com/v1", "sk", "m", deny=()).deny == frozenset()
    assert AnthropicMessages("https://h.example", "sk", "m").deny == frozenset()


def test_openai_host_strips_vendor_fields_inside_tool_calls():
    call = {"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{}"},
            "extra_content": {"google": {"thought_signature": "sig"}}}
    raw = {"role": "assistant", "content": None, "tool_calls": [call, "odd"], "reasoning_content": "r"}
    backend = _Backend(body=COMPLETION)
    OpenAIChat("https://api.openai.com/v1", "sk", "m", http_backend=backend).complete(ChatRequest([raw]))
    (sent,) = backend.sent[0]["body"]["messages"]
    assert sent == {"role": "assistant", "content": None, "tool_calls": [
        {"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{}"}}, "odd"]}
    assert call["extra_content"]  # the caller's dict is not changed
    other = _Backend(body=COMPLETION)
    OpenAIChat("https://gemini.example/v1beta/openai", "sk", "m", http_backend=other).complete(ChatRequest([raw]))
    assert other.sent[0]["body"]["messages"][0]["tool_calls"][0]["extra_content"]


@pytest.mark.parametrize("key", ["api_key", "API_KEY", "apikey", "Authorization", "x-api-key", "x_api_key", "key",
                                 "access_token", "token"])
def test_credential_like_extra_keys_are_refused(key):
    with pytest.raises(ValueError, match="must not carry credentials") as err:
        _req(extra={key: "sk-leak", "seed": 1})
    assert "sk-leak" not in str(err.value)


def test_ordinary_extra_keys_pass():
    request = _req(extra={"seed": 1, "max_completion_tokens": 5, "top_k": 3, "keywords": ["a"]})
    assert request.extra["seed"] == 1


def test_anthropic_base_query_goes_after_the_endpoint_path(server):
    server.answers.append(Answer(body=MESSAGE))
    AnthropicMessages(server.url + "/v1/?beta=1", "sk", "m").complete(_req())
    assert server.requests[0]["path"] == "/v1/messages?beta=1"
