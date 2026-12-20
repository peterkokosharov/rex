# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Bare ``rex rt``: the built-in gateway file sends KIKO_API_KEY when it is set and no key otherwise (kiko auth on/off)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ai_runtime_rex.rt.parts import BUILT_IN, BUILT_IN_KEYED, config_path
from rexlib import GatewayConfig
from rexlib.gateway import Gateway, GatewayOptions
from rexlib import ChatMessage, ChatRequest

KEY = "kk-test-key"


class _Kiko(BaseHTTPRequestHandler):
    """Needs the key (as a bearer token or x-api-key, like kiko with auth on) when ``required``."""
    required = True
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        given = (self.headers.get("Authorization") or "").removeprefix("Bearer ") or self.headers.get("x-api-key")
        type(self).seen.append(given)
        if type(self).required and given != KEY:
            data, status = b'{"error": {"message": "unauthorized"}}', 401
        else:
            data, status = json.dumps({"id": "1", "object": "chat.completion", "model": "m", "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}]}).encode(), 200
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def kiko():
    _Kiko.seen, _Kiko.required = [], True
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Kiko)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], _Kiko
    server.shutdown()
    server.server_close()


def _gateway(port, env):
    """The file config_path() picks for ``env``, with the kiko preset pointed at the mock (same key_env lines)."""
    text = config_path(env, install=None).read_text(encoding="utf-8")
    text = text.replace('preset = "kiko"', f'provider = "openai-compatible"\nmodel = "m"\nbase_url = "http://127.0.0.1:{port}/v1"')
    import tomllib
    return Gateway(GatewayConfig.from_dict(tomllib.loads(text)), GatewayOptions(env=env))


def _ask(gw):
    return gw.complete("sonnet", ChatRequest([ChatMessage.user("hello")])).choices[0]["message"]["content"]


def test_file_choice_follows_the_variable():
    assert config_path({}, install=None) == BUILT_IN
    assert config_path({"KIKO_API_KEY": "  "}, install=None) == BUILT_IN
    assert config_path({"KIKO_API_KEY": KEY}, install=None) == BUILT_IN_KEYED
    assert config_path({"KIKO_API_KEY": KEY, "AI_REX_GATEWAY": "/x/g.toml"}, install=None).name == "g.toml"
    keyed = GatewayConfig.from_toml(BUILT_IN_KEYED)
    assert {m.key_env for m in keyed.models.values()} == {"KIKO_API_KEY"}
    assert {m.key_env for m in GatewayConfig.from_toml(BUILT_IN).models.values()} == {None}


def test_auth_on_needs_the_key_and_gets_it(kiko):
    port, handler = kiko
    assert _ask(_gateway(port, {"KIKO_API_KEY": KEY})) == "hi"
    assert handler.seen == [KEY]


def test_auth_off_sends_no_key(kiko):
    port, handler = kiko
    handler.required = False
    assert _ask(_gateway(port, {})) == "hi"
    assert handler.seen == [None]


def test_auth_on_without_the_variable_fails(kiko):
    port, handler = kiko
    with pytest.raises(Exception):
        _ask(_gateway(port, {}))
