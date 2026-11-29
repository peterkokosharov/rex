# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``GatewayConfig``: model entries, classes and gateway settings from a dict or a TOML file, strictly checked.

    timezone = "UTC"              # day boundary of the daily caps; absent = the system's local time
    cooldown = 30.0               # seconds a model rests after a fallback-worthy error
    connect_timeout = 10.0
    read_timeout = 300.0

    [models.sonnet]               # the key is the model id the gateway knows it by
    preset = "anthropic"          # or provider = "anthropic" | "openai-compatible" | "fake" (+ base_url, key_env)
    model = "claude-sonnet-4-5"   # the upstream model name (default: the model id)
    context = 200000              # optional
    max_output = 8192             # optional; requests are clamped to it (step G2)
    price = { in = 3.0, out = 15.0 }   # USD per million tokens; cache_read / cache_write default to 10 % / 125 %
                                       # of in (Anthropic's multipliers; set them for other providers)

    [classes]
    large = ["sonnet", "gpt"]     # ordered: primary first, the order is the fallback order
    small = { models = ["haiku"], daily_cap_usd = 2.0 }

Every table rejects an unknown key with its name (a typo must not switch a cost cap off). ``key_env`` is the NAME
of the environment variable holding the key (``[A-Z_][A-Z0-9_]*``, not starting like a real key: ``AIza``, ``sk-``,
``nvapi-``, ``xai-``, ``gsk_``); nothing reads it here (the router does, step G2), and a refused value is never
shown. A key would go only over https or to a loopback host, so a plain-http ``base_url`` with a ``key_env`` is
refused; credentials inside a URL (user info, a key in the query), a fragment, a backslash, spaces and control
characters are refused. Every model must be in a class, a name cannot be both a class and a model id, and classes
name only known models. ``ModelConfig``, ``ClassConfig`` and ``Price`` check themselves, so a directly built
``GatewayConfig`` is as safe as one from ``from_dict``; an app's ``presets=`` table is checked the same way. Errors
are ``ConfigError`` (a ``ValueError``) naming the place (``models.sonnet.price.in``).

Public sources: the Python ``tomllib`` and ``zoneinfo`` documentation; the shape of a model entry follows the
LiteLLM Router ``model_list`` documentation (https://docs.litellm.ai/docs/routing); the cache price multipliers are
Anthropic's published prompt-caching prices.
"""

from __future__ import annotations

import datetime
import math
import re
import tomllib
from urllib.parse import urlsplit
from collections.abc import Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rexlib.providers.errors import url_secrets
from rexlib.providers.transport import check_endpoint

from .presets import FAKE, PRESETS, PROVIDERS, Preset

TOP_KEYS = ("models", "classes", "timezone", "cooldown", "connect_timeout", "read_timeout")
MODEL_KEYS = ("preset", "provider", "model", "base_url", "key_env", "context", "max_output", "price")
PRICE_KEYS = ("in", "out", "cache_read", "cache_write")
CLASS_KEYS = ("models", "daily_cap_usd")
# Default cache prices when an entry gives none: Anthropic's published prompt-caching multipliers (cache read = 10 %,
# 5-minute cache write = 125 % of the input price). Other providers price caching differently: set them explicitly.
CACHE_READ_FACTOR = 0.10
CACHE_WRITE_FACTOR = 1.25
PRICE_DIGITS = 9  # derived prices are rounded to 1e-9 USD per million tokens (no float noise like 0.30000000000000004)
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,127}")
KEY_PREFIXES = ("AIza", "sk-", "nvapi-", "xai-", "gsk_")  # how real keys start (Google, OpenAI/Anthropic, NVIDIA ...)
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")  # model ids and class names


class ConfigError(ValueError):
    """An invalid gateway configuration; the message names the place and never shows a key."""


@dataclass(frozen=True, slots=True)
class Price:
    """USD per million tokens (the unit providers publish) for input, output, cache read and cache write."""

    input: float
    output: float
    cache_read: float
    cache_write: float

    def __post_init__(self) -> None:
        for name in ("input", "output", "cache_read", "cache_write"):
            _number(getattr(self, name), f"price.{name}")


@dataclass(frozen=True, slots=True)
class ModelConfig:
    """One model entry: ``provider`` (a name of ``PROVIDERS``), upstream ``model`` name, ``base_url`` and
    ``key_env`` (``None`` for ``fake``; ``key_env`` ``None`` = no key), optional ``context`` / ``max_output``
    token counts and ``price`` (``None`` = unknown)."""

    id: str
    provider: str
    model: str
    base_url: str | None = None
    key_env: str | None = None
    context: int | None = None
    max_output: int | None = None
    price: Price | None = None

    def __post_init__(self) -> None:
        """The same checks as ``from_dict``, so a directly built entry is as safe (``key_env = ""`` -> ``None``)."""
        where = f"models.{self.id}"
        _name(self.id, "models")
        if self.provider not in PROVIDERS:
            raise ConfigError(f"{where}.provider must be one of {', '.join(PROVIDERS)}")
        _text(self.model, f"{where}.model")
        key_env = None if self.key_env is None else _key_env(self.key_env, where)
        object.__setattr__(self, "key_env", key_env)
        object.__setattr__(self, "base_url", _endpoint(self.provider, self.base_url, key_env, where))
        for size in ("context", "max_output"):
            if getattr(self, size) is not None:
                _count(getattr(self, size), f"{where}.{size}")
        if self.price is not None and not isinstance(self.price, Price):
            raise ConfigError(f"{where}.price must be a Price")


@dataclass(frozen=True, slots=True)
class ClassConfig:
    """A model class: free ``name``, ordered model ids (primary first = fallback order), optional soft daily cap."""

    name: str
    models: tuple[str, ...]
    daily_cap_usd: float | None = None

    def __post_init__(self) -> None:
        """The same checks as ``from_dict``; ``models`` becomes a tuple."""
        where = f"classes.{self.name}"
        _name(self.name, "classes")
        if isinstance(self.models, (str, bytes)) or not isinstance(self.models, (list, tuple)) or not self.models:
            raise ConfigError(f"{where}.models must be a non-empty list of model ids")
        ids = tuple(_text(member, f"{where}.models") for member in self.models)
        if len(set(ids)) != len(ids):
            raise ConfigError(f"{where}.models lists a model twice")
        object.__setattr__(self, "models", ids)
        if self.daily_cap_usd is not None:
            _number(self.daily_cap_usd, f"{where}.daily_cap_usd")


@dataclass(frozen=True)
class GatewayConfig:
    """Checked gateway configuration (``from_dict`` / ``from_toml``). ``models`` and ``classes`` are read-only
    mappings in configuration order; every check also runs on direct construction (each entry checks itself).
    Not hashable (``__hash__ = None``): it holds mappings."""

    __hash__ = None  # type: ignore[assignment]  # frozen, but its mappings are not hashable

    models: Mapping[str, ModelConfig]
    classes: Mapping[str, ClassConfig]
    timezone: str | None = None
    cooldown: float = 30.0
    connect_timeout: float = 10.0
    read_timeout: float = 300.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "models", MappingProxyType(dict(self.models)))
        object.__setattr__(self, "classes", MappingProxyType(dict(self.classes)))
        _check_links(self.models, self.classes)
        _number(self.cooldown, "cooldown")
        _number(self.connect_timeout, "connect_timeout", positive=True)
        _number(self.read_timeout, "read_timeout", positive=True)
        resolve_timezone(self.timezone)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, presets: Mapping[str, Preset] | None = None) -> GatewayConfig:
        """Build from plain data (TOML-shaped; see the module docstring). ``presets`` default: ``PRESETS``."""
        _check_keys(data, TOP_KEYS, "configuration")
        table = PRESETS if presets is None else _check_presets(presets)
        models = {mid: _parse_model(mid, raw, table) for mid, raw in _table(data, "models").items()}
        classes = {name: _parse_class(name, raw) for name, raw in _table(data, "classes").items()}
        settings = {key: _number(data[key], key) for key in ("cooldown", "connect_timeout", "read_timeout")
                    if key in data}
        timezone = data.get("timezone")
        if timezone is not None and not isinstance(timezone, str):
            raise ConfigError("timezone must be a zone name such as 'UTC' or 'Europe/Sofia'")
        return cls(models, classes, timezone, **settings)

    @classmethod
    def from_toml(cls, path: str | PathLike[str], *,
                  presets: Mapping[str, Preset] | None = None) -> GatewayConfig:
        """Read a TOML file (stdlib ``tomllib``) and build as ``from_dict``."""
        file = Path(path)
        try:
            data = tomllib.loads(file.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{file.name}: not valid TOML: {exc}") from None
        except UnicodeDecodeError:
            raise ConfigError(f"{file.name}: not UTF-8 text") from None
        return cls.from_dict(data, presets=presets)

    def targets(self) -> tuple[str, ...]:
        """Every name a caller may ask for: the class names, then the model ids, in configuration order."""
        return (*self.classes, *self.models)


def resolve_timezone(name: str | None) -> datetime.tzinfo | None:
    """The zone of the daily-cap day boundary: ``None`` = the system's local time, ``"UTC"`` needs no time zone
    database, any other IANA name is read through ``zoneinfo`` (on Windows that needs the ``tzdata`` package)."""
    if name is None:
        return None
    if name.upper() == "UTC":
        return datetime.UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"timezone {_show(name)} is not known (an IANA name; on Windows install tzdata, "
                          "or use 'UTC')") from None


def _show(name: object) -> str:
    """A configuration name for a message: ``repr``, cut to 40 characters."""
    text = str(name)
    return repr(text if len(text) <= 40 else text[:40] + "...")


def _check_keys(data: object, allowed: tuple[str, ...], where: str) -> None:
    if not isinstance(data, Mapping):
        raise ConfigError(f"{where} must be a table")
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{where}: unknown key {_show(key)}; known: {', '.join(allowed)}")


def _table(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key)
    if not isinstance(value, Mapping) or not value:
        raise ConfigError(f"{key} must be a non-empty table")
    for name in value:
        _name(name, key)
    return value


def _name(name: object, table: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ConfigError(f"{table}: name {_show(name)} is not valid (letters, digits and . _ : / @ + -; "
                          "a letter or digit first; at most 128)")
    return name


def _number(value: object, where: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConfigError(f"{where} must be a finite number")
    if value < 0 or (positive and value == 0):
        raise ConfigError(f"{where} must be {'> 0' if positive else '>= 0'}")
    return float(value)


def _count(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{where} must be a whole number > 0")
    return value


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty string")
    return value.strip()


def _parse_price(raw: object, where: str) -> Price:
    _check_keys(raw, PRICE_KEYS, where)
    raw = cast(Mapping[str, Any], raw)
    if "in" not in raw or "out" not in raw:
        raise ConfigError(f"{where} needs 'in' and 'out' (USD per million tokens)")
    given = {key: _number(raw[key], f"{where}.{key}") for key in PRICE_KEYS if key in raw}
    cache_read = given.get("cache_read", round(given["in"] * CACHE_READ_FACTOR, PRICE_DIGITS))
    cache_write = given.get("cache_write", round(given["in"] * CACHE_WRITE_FACTOR, PRICE_DIGITS))
    return Price(given["in"], given["out"], cache_read, cache_write)


def _parse_model(model_id: str, raw: object, presets: Mapping[str, Preset]) -> ModelConfig:
    where = f"models.{model_id}"
    _check_keys(raw, MODEL_KEYS, where)
    raw = cast(Mapping[str, Any], raw)
    preset = _preset(raw, where, presets)
    provider = preset.provider if preset else _text(raw.get("provider"), f"{where}.provider")
    if provider not in PROVIDERS:
        raise ConfigError(f"{where}.provider must be one of {', '.join(PROVIDERS)}")
    base_url = raw.get("base_url", preset.base_url if preset else None)
    key_env = _key_env(raw["key_env"], where) if "key_env" in raw else (preset.key_env if preset else None)
    base_url = _endpoint(provider, base_url, key_env, where)
    price = _parse_price(raw["price"], f"{where}.price") if "price" in raw else None
    sizes = {key: _count(raw[key], f"{where}.{key}") for key in ("context", "max_output") if key in raw}
    model = _text(raw.get("model", model_id), f"{where}.model")
    return ModelConfig(model_id, provider, model, base_url, key_env, price=price, **sizes)


def _preset(raw: Mapping[str, Any], where: str, presets: Mapping[str, Preset]) -> Preset | None:
    if "preset" not in raw:
        if "provider" not in raw:
            raise ConfigError(f"{where} needs 'preset' (one of {', '.join(presets)}) or 'provider'")
        return None
    if "provider" in raw:
        raise ConfigError(f"{where}: give 'preset' or 'provider', not both")
    name = raw["preset"]
    if not isinstance(name, str) or name not in presets:
        raise ConfigError(f"{where}.preset {_show(name)} is not known; known: {', '.join(presets)}")
    return presets[name]


def _check_presets(presets: Mapping[str, Preset]) -> Mapping[str, Preset]:
    """An app's presets table: every entry a ``Preset`` with a known provider, a valid ``key_env`` and endpoint."""
    if not isinstance(presets, Mapping):
        raise ConfigError("presets must be a mapping of name -> Preset")
    for name, preset in presets.items():
        where = f"presets.{_name(name, 'presets')}"
        if not isinstance(preset, Preset):
            raise ConfigError(f"{where} must be a Preset")
        if preset.provider not in PROVIDERS:
            raise ConfigError(f"{where}.provider must be one of {', '.join(PROVIDERS)}")
        key_env = None if preset.key_env is None else _key_env(preset.key_env, where)
        if preset.provider != FAKE:
            _endpoint(preset.provider, preset.base_url, key_env, where)
    return presets


def _key_env(value: object, where: str) -> str | None:
    """The variable NAME (upper case); ``""`` = no key. Anything else, and anything starting like a real key, is
    refused without echoing it (it may be a pasted key)."""
    if value == "":
        return None
    if not isinstance(value, str) or not _ENV_NAME.fullmatch(value) or value.startswith(KEY_PREFIXES):
        raise ConfigError(f"{where}.key_env must be the NAME of an environment variable (upper-case letters, "
                          "digits, '_'), never the key itself (value not shown)")
    return value


def _endpoint(provider: str, base_url: object, key_env: str | None, where: str) -> str | None:
    if provider == FAKE:
        if base_url is not None or key_env is not None:
            raise ConfigError(f"{where}: provider 'fake' takes no base_url or key_env")
        return None
    url = _text(base_url, f"{where}.base_url")
    if "\\" in url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ConfigError(f"{where}.base_url holds a backslash, a space or a control character (not shown)")
    try:
        if urlsplit(url).fragment or "#" in url:
            raise ConfigError(f"{where}.base_url must not carry a fragment ('#...')")
        if url_secrets(url):
            raise ConfigError(f"{where}.base_url carries credentials (user info or a key in the query; not shown); "
                              "name the key's variable in key_env")
        check_endpoint(url, key_env)
    except ConfigError:
        raise
    except ValueError as exc:  # check_endpoint shows the URL without credentials; urlsplit errors show nothing
        raise ConfigError(f"{where}.base_url: {exc}") from None
    return url


def _parse_class(name: str, raw: object) -> ClassConfig:
    where = f"classes.{name}"
    if isinstance(raw, (list, tuple)):
        raw = {"models": raw}
    _check_keys(raw, CLASS_KEYS, where)
    raw = cast(Mapping[str, Any], raw)
    cap = _number(raw["daily_cap_usd"], f"{where}.daily_cap_usd") if "daily_cap_usd" in raw else None
    return ClassConfig(name, raw.get("models"), cap)  # type: ignore[arg-type]  # ClassConfig checks the list


def _check_links(models: Mapping[str, ModelConfig], classes: Mapping[str, ClassConfig]) -> None:
    if not models or not classes:
        raise ConfigError("a gateway needs at least one model and one class")
    filed = [(key, entry.id) for key, entry in models.items()] + [(k, c.name) for k, c in classes.items()]
    for key, name in filed:
        if key != name:
            raise ConfigError(f"entry {_show(key)} is filed under another name ({_show(name)})")
    both = sorted(classes.keys() & models.keys())
    if both:
        raise ConfigError(f"{_show(both[0])} is both a class and a model id (a target must be one or the other)")
    listed: set[str] = set()
    for name, entry in classes.items():
        for member in entry.models:
            if member not in models:
                raise ConfigError(f"classes.{name} lists unknown model {_show(member)}")
            listed.add(member)
    for model_id in models:
        if model_id not in listed:
            raise ConfigError(f"model {_show(model_id)} is in no class (a model in no class is unusable)")
