# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The ``rex rt`` prompt label and banner name follow the backend: ``ai-rex`` with an EXTERNAL kiko (a running kiko on
this machine, same detection as the kiko line of ``rex sysinfo``), ``rex`` otherwise."""
from ai_runtime_rex.appkit import backend
from ai_runtime_rex.rt import parts

UP, DOWN = (lambda url: (True, "HTTP 200")), (lambda url: (False, "refused"))


def test_external_kiko_is_loopback_and_answering():
    assert backend.external_kiko("http://127.0.0.1:4000/v1", UP)
    assert not backend.external_kiko("http://127.0.0.1:4000/v1", DOWN)               # kiko not running
    assert not backend.external_kiko("https://api.openai.com/v1", UP)                 # a direct provider
    assert not backend.external_kiko("", UP)
    assert not backend.external_kiko("http://127.0.0.1:4000", lambda url: 1 / 0)     # a probe never raises


def test_product_name():
    assert backend.product_name("http://localhost:4000/v1", UP) == "ai-rex"
    assert backend.product_name("http://localhost:4000/v1", DOWN) == "rex"
    assert backend.product_name("https://openrouter.ai/api/v1", UP) == "rex"


def test_prompt_label_with_an_external_kiko(monkeypatch, tmp_path):
    monkeypatch.setattr(parts, "product_name", lambda url: backend.product_name(url, UP))
    assert parts.options(tmp_path, base_url="http://127.0.0.1:4000/v1").prompt == "ai-rex> "


def test_prompt_label_without_kiko_or_with_direct_providers(monkeypatch, tmp_path):
    monkeypatch.setattr(parts, "product_name", lambda url: backend.product_name(url, DOWN))
    assert parts.options(tmp_path, base_url="http://127.0.0.1:4000/v1").prompt == "rex> "
    assert parts.options(tmp_path).prompt == "rex> "          # no base URL known: the old label
    monkeypatch.setattr(parts, "product_name", lambda url: backend.product_name(url, UP))
    assert parts.options(tmp_path, base_url="https://api.openai.com/v1").prompt == "rex> "


def test_banner_name_follows_the_same_rule(monkeypatch):
    from rexlib import GatewayConfig
    cfg = GatewayConfig.from_toml(parts.BUILT_IN)
    monkeypatch.setattr(parts, "product_name", lambda url: backend.product_name(url, UP))
    assert "ai-rex 0." in parts.banner(cfg) and parts.first_base_url(cfg).startswith("http://127.0.0.1:4000")
    monkeypatch.setattr(parts, "product_name", lambda url: backend.product_name(url, DOWN))
    head = parts.banner(cfg).splitlines()[0]
    assert "ai-rex" not in head and "rex 0." in head
