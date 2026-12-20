# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step G1: ``GatewayConfig`` (strict keys, ``from_dict`` / ``from_toml``) and the provider presets."""

from __future__ import annotations

import dataclasses
import datetime
from types import MappingProxyType
from urllib.parse import urlsplit

import pytest

from rexlib.gateway import (PRESETS, ClassConfig, ConfigError, GatewayConfig, ModelConfig, Preset, Price,
                            resolve_timezone)
from rexlib.providers.transport import is_loopback

SECRET = "sk-ant-api03-SECRETSECRETSECRET"


def _config(models: dict[str, object], classes: dict[str, object] | None = None, **top: object) -> GatewayConfig:
    return GatewayConfig.from_dict({"models": models, "classes": classes or {"c": list(models)}, **top})


def _error(data: dict[str, object], **kwargs: object) -> str:
    with pytest.raises(ConfigError) as info:
        GatewayConfig.from_dict(data, **kwargs)  # type: ignore[arg-type]
    return str(info.value)


FULL = {
    "timezone": "UTC", "cooldown": 15, "connect_timeout": 5.0, "read_timeout": 120,
    "models": {
        "sonnet": {"preset": "anthropic", "model": "claude-sonnet-4-5", "context": 200000, "max_output": 8192,
                   "price": {"in": 3.0, "out": 15}},
        "gpt": {"preset": "openai", "model": "gpt-4o", "price": {"in": 2.5, "out": 10, "cache_read": 1.25,
                                                                   "cache_write": 0}},
        "local": {"provider": "openai-compatible", "base_url": "http://127.0.0.1:11434/v1"},
        "proxy": {"preset": "kiko", "base_url": "http://localhost:4001/v1", "key_env": "KIKO_TOKEN"},
    },
    "classes": {"large": ["sonnet", "gpt"], "small": {"models": ["local", "proxy"], "daily_cap_usd": 2}},
}


def test_full_configuration():
    config = GatewayConfig.from_dict(FULL)
    sonnet = config.models["sonnet"]
    assert sonnet == ModelConfig("sonnet", "anthropic", "claude-sonnet-4-5", "https://api.anthropic.com",
                                 "ANTHROPIC_API_KEY", 200000, 8192, sonnet.price)
    assert sonnet.price is not None and (sonnet.price.input, sonnet.price.output) == (3.0, 15.0)
    assert (sonnet.price.cache_read, sonnet.price.cache_write) == (0.3, 3.75)  # rounded: no float noise
    assert config.models["gpt"].price == Price(2.5, 10.0, 1.25, 0.0)  # explicit cache prices win, 0 allowed
    local = config.models["local"]
    assert (local.model, local.key_env, local.price, local.context) == ("local", None, None, None)
    proxy = config.models["proxy"]  # a preset's base_url and key_env are overridden by the entry
    assert (proxy.base_url, proxy.key_env) == ("http://localhost:4001/v1", "KIKO_TOKEN")
    assert config.classes["large"] == ClassConfig("large", ("sonnet", "gpt"), None)
    assert config.classes["small"] == ClassConfig("small", ("local", "proxy"), 2.0)
    assert (config.timezone, config.cooldown, config.connect_timeout, config.read_timeout) == ("UTC", 15, 5, 120)
    assert config.targets() == ("large", "small", "sonnet", "gpt", "local", "proxy")


def test_defaults():
    config = _config({"m": {"provider": "fake"}})
    assert (config.timezone, config.cooldown, config.connect_timeout, config.read_timeout) == (None, 30, 10, 300)
    assert config.models["m"] == ModelConfig("m", "fake", "m")


def test_from_toml_equals_from_dict(tmp_path):
    path = tmp_path / "gateway.toml"
    path.write_text('''
timezone = "UTC"
cooldown = 15
connect_timeout = 5.0
read_timeout = 120

[models.sonnet]
preset = "anthropic"
model = "claude-sonnet-4-5"
context = 200000
max_output = 8192
price = { in = 3.0, out = 15 }

[models.gpt]
preset = "openai"
model = "gpt-4o"
price = { in = 2.5, out = 10, cache_read = 1.25, cache_write = 0 }

[models.local]
provider = "openai-compatible"
base_url = "http://127.0.0.1:11434/v1"

[models.proxy]
preset = "kiko"
base_url = "http://localhost:4001/v1"
key_env = "KIKO_TOKEN"

[classes]
large = ["sonnet", "gpt"]
small = { models = ["local", "proxy"], daily_cap_usd = 2 }
''', encoding="utf-8")
    assert GatewayConfig.from_toml(path) == GatewayConfig.from_dict(FULL)
    assert GatewayConfig.from_toml(str(path)) == GatewayConfig.from_dict(FULL)


def test_bad_toml_names_the_file_only(tmp_path):
    path = tmp_path / "broken.toml"
    path.write_text(f'[models.m]\nkey_env = "{SECRET}\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="broken.toml: not valid TOML") as info:
        GatewayConfig.from_toml(path)
    assert SECRET not in str(info.value)
    path.write_bytes(b"\xff\xfe = 1")
    with pytest.raises(ConfigError, match="not UTF-8"):
        GatewayConfig.from_toml(path)
    with pytest.raises(FileNotFoundError):
        GatewayConfig.from_toml(tmp_path / "missing.toml")


@pytest.mark.parametrize(("data", "message"), [
    ({"models": {"m": {"provider": "fake"}}, "classes": {"c": ["m"]}, "daily_cap": 1},
     "configuration: unknown key 'daily_cap'"),
    ({"models": {"m": {"provider": "fake", "max_tokens": 1}}, "classes": {"c": ["m"]}},
     "models.m: unknown key 'max_tokens'"),
    ({"models": {"m": {"provider": "fake", "price": {"in": 1, "out": 1, "input": 2}}}, "classes": {"c": ["m"]}},
     "models.m.price: unknown key 'input'"),
    ({"models": {"m": {"provider": "fake"}}, "classes": {"c": {"models": ["m"], "daily_cap": 1}}},
     "classes.c: unknown key 'daily_cap'"),
])
def test_unknown_keys_are_named(data, message):
    assert message in _error(data)


def test_unknown_key_message_lists_the_known_ones_and_cuts_long_names():
    message = _error({"models": {"m": {"provider": "fake"}}, "classes": {"c": ["m"]}, "x" * 100: 1})
    assert "known: models, classes, timezone" in message and "x" * 41 not in message


GEMINI_SHAPED = "AIzaSyD3xAmPlE_kEy0123456789abcdefghijk"


@pytest.mark.parametrize("value", [SECRET, "sk-proj-abc", "my key", "1ABC", 5, ["A"], GEMINI_SHAPED, "AIzaSyABC_123",
                                   "openai_api_key", "Gemini_Key", "gsk_ABC123", "nvapi-abc", "xai-abc"])
def test_key_env_must_be_a_variable_name_and_is_never_shown(value):
    message = _error({"models": {"m": {"preset": "openai", "key_env": value}}, "classes": {"c": ["m"]}})
    assert "models.m.key_env must be the NAME of an environment variable" in message
    assert str(value) not in message


def test_empty_key_env_means_no_key():
    assert _config({"m": {"preset": "openai", "key_env": ""}}).models["m"].key_env is None


def test_key_goes_only_over_https_or_to_loopback():
    remote = {"provider": "openai-compatible", "base_url": "http://llm.example/v1"}
    assert "refusing to send credentials over plain http to llm.example" in _error(
        {"models": {"m": {**remote, "key_env": "K"}}, "classes": {"c": ["m"]}})
    assert _config({"m": remote}).models["m"].key_env is None  # no key: plain http allowed
    for url in ("http://127.0.0.1:4000/v1", "http://localhost:4000", "http://[::1]:4000/v1", "https://llm.example"):
        _config({"m": {"provider": "openai-compatible", "base_url": url, "key_env": "K"}})
    message = _error({"models": {"m": {**remote, "base_url": "http://127.evil.example/v1", "key_env": "K"}},
                      "classes": {"c": ["m"]}})
    assert "plain http" in message


@pytest.mark.parametrize("url", [f"https://user:{SECRET}@llm.example/v1", f"https://llm.example/v1?api_key={SECRET}",
                                 f"https://{SECRET}@llm.example/v1"])
def test_credentials_in_the_url_are_refused_and_not_shown(url):
    message = _error({"models": {"m": {"provider": "openai-compatible", "base_url": url}}, "classes": {"c": ["m"]}})
    assert "models.m.base_url carries credentials" in message and SECRET not in message


@pytest.mark.parametrize(("url", "message"), [("ftp://llm.example", "must start with http:// or https://"),
                                              ("http://[::1", "models.m.base_url:"), ("", "non-empty string"),
                                              (5, "non-empty string")])
def test_bad_base_urls(url, message):
    assert message in _error({"models": {"m": {"provider": "openai-compatible", "base_url": url}},
                              "classes": {"c": ["m"]}})


@pytest.mark.parametrize(("entry", "message"), [
    ({"model": "x"}, "models.m needs 'preset' (one of anthropic, openai"),
    ({"preset": "anthropic", "provider": "anthropic"}, "give 'preset' or 'provider', not both"),
    ({"preset": "azure"}, "models.m.preset 'azure' is not known; known: anthropic"),
    ({"provider": "bedrock", "base_url": "https://x.example"}, "models.m.provider must be one of anthropic, "
                                                                 "openai-compatible, fake"),
    ({"provider": "openai-compatible"}, "models.m.base_url must be a non-empty string"),
    ({"provider": "fake", "base_url": "https://x.example"}, "provider 'fake' takes no base_url or key_env"),
    ({"provider": "fake", "key_env": "K"}, "provider 'fake' takes no base_url or key_env"),
    ({"provider": "fake", "model": ""}, "models.m.model must be a non-empty string"),
    ({"provider": "fake", "context": 0}, "models.m.context must be a whole number > 0"),
    ({"provider": "fake", "max_output": 1.5}, "models.m.max_output must be a whole number > 0"),
    ({"provider": "fake", "max_output": True}, "models.m.max_output must be a whole number > 0"),
    ({"provider": "fake", "price": {"in": 1}}, "models.m.price needs 'in' and 'out'"),
    ({"provider": "fake", "price": {"in": -1, "out": 1}}, "models.m.price.in must be >= 0"),
    ({"provider": "fake", "price": {"in": float("nan"), "out": 1}}, "models.m.price.in must be a finite number"),
    ({"provider": "fake", "price": {"in": "3", "out": 1}}, "models.m.price.in must be a finite number"),
    ({"provider": "fake", "price": 3}, "models.m.price must be a table"),
    ("fake", "models.m must be a table"),
])
def test_bad_model_entries(entry, message):
    assert message in _error({"models": {"m": entry}, "classes": {"c": ["m"]}})


@pytest.mark.parametrize(("classes", "message"), [
    ({"c": []}, "classes.c.models must be a non-empty list of model ids"),
    ({"c": {"daily_cap_usd": 1}}, "classes.c.models must be a non-empty list"),
    ({"c": ["m", "m"]}, "classes.c.models lists a model twice"),
    ({"c": ["m", "ghost"]}, "classes.c lists unknown model 'ghost'"),
    ({"c": ["m", 3]}, "classes.c.models must be a non-empty string"),
    ({"c": {"models": ["m"], "daily_cap_usd": -1}}, "classes.c.daily_cap_usd must be >= 0"),
    ({"c": {"models": ["m"], "daily_cap_usd": False}}, "classes.c.daily_cap_usd must be a finite number"),
    ({"c": "m"}, "classes.c must be a table"),
    ({}, "classes must be a non-empty table"),
    ({"m": ["m"]}, "'m' is both a class and a model id"),
    ({"bad name": ["m"]}, "classes: name 'bad name' is not valid"),
])
def test_bad_classes(classes, message):
    assert message in _error({"models": {"m": {"provider": "fake"}}, "classes": classes})


def test_every_model_must_be_in_a_class():
    message = _error({"models": {"m": {"provider": "fake"}, "spare": {"provider": "fake"}}, "classes": {"c": ["m"]}})
    assert "model 'spare' is in no class" in message


@pytest.mark.parametrize(("top", "message"), [
    ({"cooldown": -1}, "cooldown must be >= 0"), ({"connect_timeout": 0}, "connect_timeout must be > 0"),
    ({"read_timeout": float("inf")}, "read_timeout must be a finite number"),
    ({"cooldown": "30"}, "cooldown must be a finite number"), ({"timezone": 1}, "timezone must be a zone name"),
    ({"timezone": "Nowhere/Never"}, "timezone 'Nowhere/Never' is not known"),
    ({"timezone": "../etc/passwd"}, "is not known"),
])
def test_bad_settings(top, message):
    assert message in _error({"models": {"m": {"provider": "fake"}}, "classes": {"c": ["m"]}, **top})


def test_cooldown_zero_is_allowed():
    assert _config({"m": {"provider": "fake"}}, cooldown=0).cooldown == 0


def test_top_level_must_be_tables():
    assert "configuration must be a table" in _error([])  # type: ignore[arg-type]
    assert "models must be a non-empty table" in _error({"classes": {"c": ["m"]}})
    assert "models: name '' is not valid" in _error({"models": {"": {"provider": "fake"}}, "classes": {"c": [""]}})


def test_model_ids_may_carry_vendor_punctuation():
    ids = ("claude-sonnet-4.5", "openai/gpt-4o", "llama3:8b", "nvidia@nemotron+super_v1")
    config = _config({i: {"provider": "fake"} for i in ids})
    assert tuple(config.models) == ids


def test_timezones():
    assert resolve_timezone(None) is None
    assert resolve_timezone("UTC") is datetime.UTC and resolve_timezone("utc") is datetime.UTC
    try:
        zone = resolve_timezone("Europe/Sofia")
    except ConfigError as exc:  # Windows without the tzdata package: the message says what to do
        assert "install tzdata" in str(exc)
    else:
        assert zone is not None and str(zone) == "Europe/Sofia"


def test_config_is_read_only():
    config = GatewayConfig.from_dict(FULL)
    assert isinstance(config.models, MappingProxyType) and isinstance(config.classes, MappingProxyType)
    with pytest.raises(TypeError):
        config.models["x"] = config.models["sonnet"]  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.cooldown = 1  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.models["sonnet"].model = "other"  # type: ignore[misc]


@pytest.mark.parametrize(("url", "ok"), [
    ("HTTP://llm.example/v1", False), ("HTTPS://llm.example/v1", True), ("http://127.5.6.7:4000/v1", True),
    ("http://[::ffff:127.0.0.1]:4000/v1", True), ("http://[0:0:0:0:0:0:0:1]:4000/v1", True),
    ("http://localhost.:4000/v1", False), ("http://127.0.0.1.evil.example/v1", False),
])
def test_key_endpoint_hosts(url, ok):
    entry = {"provider": "openai-compatible", "base_url": url, "key_env": "K"}
    if ok:
        assert _config({"m": entry}).models["m"].base_url == url
    else:
        assert "plain http" in _error({"models": {"m": entry}, "classes": {"c": ["m"]}})


@pytest.mark.parametrize(("url", "message"), [
    ("http://127.0.0.1@evil.com/v1", "carries credentials"),
    ("http://127.0.0.1%2f@evil.com/v1", "carries credentials"),
    ("http://evil.com%2f@127.0.0.1/v1", "carries credentials"),
    ("http://127.0.0.1\\@evil.com/v1", "backslash"),
    ("http://evil.com\\@127.0.0.1/v1", "backslash"),
    ("http://127.0.0.1:4000/v1#frag", "fragment"),
    ("https://llm.example/v1#", "fragment"),
    ("https://llm.example/v 1", "space"),
])
def test_tricky_base_urls_are_refused(url, message):
    entry = {"provider": "openai-compatible", "base_url": url, "key_env": "K"}
    text = _error({"models": {"m": entry}, "classes": {"c": ["m"]}})
    assert message in text and "evil.com" not in text


def test_direct_construction_is_as_safe_as_from_dict():
    with pytest.raises(ConfigError, match="key_env must be the NAME") as info:
        ModelConfig("m", "openai-compatible", "m", "https://llm.example/v1", GEMINI_SHAPED)
    assert GEMINI_SHAPED not in str(info.value)
    with pytest.raises(ConfigError, match="plain http"):
        ModelConfig("m", "openai-compatible", "m", "http://llm.example/v1", "K")
    with pytest.raises(ConfigError, match="carries credentials"):
        ModelConfig("m", "openai-compatible", "m", f"https://u:{SECRET}@llm.example/v1")
    with pytest.raises(ConfigError, match="provider 'fake' takes no base_url"):
        ModelConfig("m", "fake", "m", "https://llm.example")
    with pytest.raises(ConfigError, match="provider must be one of"):
        ModelConfig("m", "bedrock", "m")
    with pytest.raises(ConfigError, match="context must be a whole number"):
        ModelConfig("m", "fake", "m", context=0)
    with pytest.raises(ConfigError, match="price must be a Price"):
        ModelConfig("m", "fake", "m", price={"in": 1})  # type: ignore[arg-type]
    with pytest.raises(ConfigError, match="price.input must be >= 0"):
        Price(-1, 0, 0, 0)
    assert ModelConfig("m", "openai-compatible", "m", "https://llm.example/v1", "").key_env is None
    assert ClassConfig("c", ["a", "b"]).models == ("a", "b")  # type: ignore[arg-type]  # a list becomes a tuple
    with pytest.raises(ConfigError, match="lists a model twice"):
        ClassConfig("c", ("a", "a"))
    with pytest.raises(ConfigError, match="non-empty list"):
        ClassConfig("c", "ab")  # type: ignore[arg-type]
    with pytest.raises(ConfigError, match="daily_cap_usd must be >= 0"):
        ClassConfig("c", ("a",), -1.0)
    with pytest.raises(ConfigError, match="name 'bad name' is not valid"):
        ClassConfig("bad name", ("a",))


def test_config_is_not_hashable():
    with pytest.raises(TypeError):
        hash(GatewayConfig.from_dict(FULL))


def test_presets_supplied_by_an_app_are_checked():
    data = {"models": {"m": {"preset": "x"}}, "classes": {"c": ["m"]}}
    assert "presets.x must be a Preset" in _error(data, presets={"x": {"provider": "fake"}})
    message = _error(data, presets={"x": Preset("openai-compatible", "https://llm.example/v1", GEMINI_SHAPED)})
    assert "presets.x.key_env must be the NAME" in message and GEMINI_SHAPED not in message
    assert "presets.x.base_url: refusing" in _error(data, presets={"x": Preset("openai-compatible",
                                                                              "http://llm.example/v1", "K")})
    assert "presets.x.provider must be one of" in _error(data, presets={"x": Preset("grpc", "https://a.example")})
    assert "presets must be a mapping" in _error(data, presets=[("x", PRESETS["openai"])])


def test_direct_construction_is_checked_too():
    model = ModelConfig("m", "fake", "m")
    assert GatewayConfig({"m": model}, {"c": ClassConfig("c", ("m",))}).targets() == ("c", "m")
    with pytest.raises(ConfigError, match="lists unknown model 'x'"):
        GatewayConfig({"m": model}, {"c": ClassConfig("c", ("m", "x"))})
    with pytest.raises(ConfigError, match="filed under another name"):
        GatewayConfig({"other": model}, {"c": ClassConfig("c", ("other",))})
    with pytest.raises(ConfigError, match="read_timeout must be > 0"):
        GatewayConfig({"m": model}, {"c": ClassConfig("c", ("m",))}, read_timeout=0)
    with pytest.raises(ConfigError, match="at least one model and one class"):
        GatewayConfig({}, {})


def test_presets_table():
    with pytest.raises(TypeError):
        PRESETS["mine"] = Preset("fake", "")  # type: ignore[index]
    for name, preset in PRESETS.items():
        host = urlsplit(preset.base_url).hostname or ""
        if is_loopback(host):
            assert preset.key_env is None, name  # local proxies carry no key variable
        else:
            assert preset.base_url.startswith("https://") and preset.key_env, name
        _config({"m": {"preset": name}})  # every preset passes the endpoint check
    assert PRESETS["gemini"].base_url.endswith("/v1beta/openai")  # a path other than /v1 is the API root
    assert PRESETS["anthropic"].provider == "anthropic"
    assert {p.provider for n, p in PRESETS.items() if n != "anthropic"} == {"openai-compatible"}


def test_an_app_passes_an_extended_presets_table():
    presets = {**PRESETS, "office": Preset("openai-compatible", "https://llm.example/v1", "OFFICE_KEY")}
    config = GatewayConfig.from_dict({"models": {"m": {"preset": "office"}}, "classes": {"c": ["m"]}},
                                     presets=presets)
    assert (config.models["m"].base_url, config.models["m"].key_env) == ("https://llm.example/v1", "OFFICE_KEY")
    assert "office" not in PRESETS
    assert "preset 'office' is not known" in _error({"models": {"m": {"preset": "office"}}, "classes": {"c": ["m"]}})


def test_configuration_reads_no_environment(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert _config({"m": {"preset": "anthropic"}}).models["m"].key_env == "ANTHROPIC_API_KEY"  # resolved in G2
