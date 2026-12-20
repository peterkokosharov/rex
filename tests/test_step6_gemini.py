# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Cleanup step 6: no native Gemini adapter; provider=gemini selects Google's OpenAI-compatible endpoint."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.runtime import providers as pv
from ai_runtime_rex.runtime import rexconfig
from ai_runtime_rex.runtime.envconfig import (GEMINI_MODEL, GEMINI_OPENAI_URL, detect_provider, resolve_endpoint)

KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AI_REX_API_KEY", "LITELLM_API_KEY", "OPENAI_API_KEY",
        "AI_REX_PROVIDER", "AI_REX_BASE_URL", "LITELLM_BASE_URL", "AI_REX_MODEL", "AI_REX_PORT")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)


def test_no_gemini_adapter_left():
    assert not any("gemini" in n.lower() for n in dir(pv))


def test_gemini_provider_maps_to_the_openai_compatible_endpoint():
    out = resolve_endpoint(provider="gemini", environ={"GEMINI_API_KEY": "g"})
    assert out["provider"] == "openai"
    assert out["base_url"] == GEMINI_OPENAI_URL == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert out["model"] == GEMINI_MODEL and out["api_key"] == "g"


def test_gemini_accepts_google_api_key_and_flags_win():
    out = resolve_endpoint(provider="gemini", model="m", environ={"GOOGLE_API_KEY": "gg"})
    assert out["api_key"] == "gg" and out["model"] == "m"
    out = resolve_endpoint(provider="gemini", environ={"GEMINI_API_KEY": "a", "GOOGLE_API_KEY": "b"})
    assert out["api_key"] == "a"
    out = resolve_endpoint(provider="gemini", base_url="https://proxy.example/v1", environ={"GEMINI_API_KEY": "a"})
    assert out["base_url"] == "https://proxy.example/v1"  # an explicit URL is kept as given


def test_old_native_bare_host_is_upgraded_to_the_openai_endpoint():
    out = resolve_endpoint(provider="gemini", base_url="https://generativelanguage.googleapis.com",
                           environ={"GEMINI_API_KEY": "a"})
    assert out["base_url"] == GEMINI_OPENAI_URL


def test_gemini_without_key_is_a_clear_error():
    with pytest.raises(ValueError, match="GEMINI_API_KEY or GOOGLE_API_KEY"):
        resolve_endpoint(provider="gemini", environ={})
    out = resolve_endpoint(provider="gemini", environ={}, strict=False)
    origins: dict = {}
    resolve_endpoint(provider="gemini", environ={}, strict=False, origins=origins)
    assert "missing" in origins["api_key"] and out["provider"] == "openai"


def test_gemini_from_env_and_rex_config(tmp_path):
    assert resolve_endpoint(environ={"AI_REX_PROVIDER": "gemini", "GEMINI_API_KEY": "k"})["base_url"] == GEMINI_OPENAI_URL
    p = tmp_path / "rex.config"
    p.write_text("[backend.g]\nprovider = gemini\napi_key_env = GEMINI_API_KEY\n", encoding="utf-8")
    cfg = rexconfig.load(p)
    assert cfg.backends["g"]["provider"].value == "gemini"
    out = resolve_endpoint(environ={"GEMINI_API_KEY": "k"}, file={k: (v.value, "t") for k, v in cfg.backends["g"].items()})
    assert out["provider"] == "openai" and out["base_url"] == GEMINI_OPENAI_URL


def test_auto_never_selects_a_native_gemini_wire():
    for url in ("https://generativelanguage.googleapis.com", "https://generativelanguage.googleapis.com/v1beta/openai/"):
        assert detect_provider("auto", url) == "openai" and detect_provider(None, url) == "openai"
    assert detect_provider("gemini", None) == "openai"


def test_make_llm_rejects_a_raw_gemini_config_with_the_new_form():
    from ai_runtime_rex.core.config import Config

    with pytest.raises(ValueError, match=r"v1beta/openai/"):
        pv.make_llm(Config({"liteLLM": {"provider": "gemini", "api_key": "k"}}))


# ---- recorded fixture: Gemini through the OpenAI client -----------------------------------------------------

SEEN: list[dict] = []


class _Gemini(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        chunks = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hel"}}]},
                  {"choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}]}]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for c in chunks:
            self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def test_agent_gemini_through_the_openai_wire(monkeypatch):
    SEEN.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Gemini)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("GEMINI_API_KEY", "g-secret")
        url = f"http://127.0.0.1:{srv.server_address[1]}/v1beta/openai/"
        out = Agent(provider="gemini", base_url=url, model="gemini-3.8-flash", tools=[]).run("hi")
    finally:
        srv.shutdown()
    assert out == "Hello"
    assert SEEN[0]["path"] == "/v1beta/openai/chat/completions"
    assert SEEN[0]["auth"] == "Bearer g-secret"
    assert SEEN[0]["body"]["model"] == "gemini-3.8-flash"
