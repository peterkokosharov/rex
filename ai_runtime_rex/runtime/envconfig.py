# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Environment-only configuration of the ``ai-rex`` command and of the embeddable ``Agent``.

Nothing is written. Precedence: flag/argument > environment > rex.config backend (if given) > default. Variables (all optional):

- ``AI_REX_MODEL``     model name, default ``sonnet`` (``claude-sonnet-5-5`` for native Anthropic, ``gemini-3.8-flash`` for ``gemini``)
- ``AI_REX_PROVIDER``  ``auto`` (default) | ``openai`` | ``anthropic`` | ``gemini`` (``gemini`` is only a shortcut for the
  OpenAI-compatible endpoint of Google, see ``GEMINI_OPENAI_URL``; there is no native Gemini adapter)
- ``AI_REX_BASE_URL``  gateway base URL (``LITELLM_BASE_URL`` is the fallback); wins over ``AI_REX_PORT``
- ``AI_REX_PORT``      port of the local gateway, default ``4000``

Endpoint precedence: ``--base-url`` > ``--port`` > ``AI_REX_BASE_URL`` > ``AI_REX_PORT`` > ``http://127.0.0.1:4000``
(a flag always beats the environment; within each level the full URL beats the port).
- ``AI_REX_API_KEY``   API key; else the provider's own variable (``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``,
  ``GEMINI_API_KEY`` / ``GOOGLE_API_KEY``), else ``LITELLM_API_KEY``. ``--api-key-env NAME`` names another variable. Local kiko needs none.
  A rex.config backend with ``api_key_env`` uses only that variable: ``AI_REX_API_KEY`` is never sent to it.
- ``AI_REX_TIMEOUT``   HTTP timeout in seconds, default 600 (one model step through a gateway can take minutes)
- ``AI_REX_MAX_TOKENS`` output token limit of the native Anthropic adapter (default 32000 for Sonnet/Opus, else 8192)
- ``AI_REX_<SECTION>__<KEY>`` any other engine setting, e.g. ``AI_REX_AGENT__MAX_STEPS=30``

A ``rex.config`` backend (``runtime.rexconfig``) can be passed as ``file``: it sits between the environment
and the defaults (flag > environment > rex.config > default).

Keys are only ever read from the environment; nothing here prints or logs them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

from ai_runtime_rex.core.config import Config

DEFAULT_MODEL = "sonnet"
DEFAULT_PORT = 4000
NO_KEY = "none"  # the HTTP client insists on a key; local kiko ignores it
PROVIDERS = ("auto", "openai", "anthropic", "gemini")
PUBLIC_URL = {"anthropic": "https://api.anthropic.com"}
PUBLIC_MODEL = {"anthropic": "claude-sonnet-5-5"}
KEY_ENV = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
# provider=gemini is not a wire format: it selects the OpenAI wire format with these defaults (same key variables).
GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_KEY_ENVS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def detect_provider(provider: Optional[str], base_url: Optional[str]) -> str:
    """The wire format: ``openai`` or ``anthropic``. ``gemini`` is an alias of ``openai`` (see GEMINI_OPENAI_URL);
    auto = OpenAI-compatible unless the base URL names Anthropic."""
    if provider == "gemini":
        return "openai"
    if provider and provider != "auto":
        return provider
    host = (urlparse(base_url or "").hostname or "").lower()
    return "anthropic" if host.endswith("anthropic.com") else "openai"


def _is_gemini_host(base_url: Optional[str]) -> bool:
    return (urlparse(base_url or "").hostname or "").lower().endswith("generativelanguage.googleapis.com")


@dataclass
class _Sources:
    """What ``resolve_endpoint`` reads besides its arguments, and where it notes each value's origin."""
    env: Mapping[str, str]
    file: dict
    strict: bool
    src: dict[str, str] = field(default_factory=dict)

    def layered(self, key: str, given: Any, given_set: bool, env_name: str) -> tuple[bool, Any]:
        """``given`` (a flag) > ``env_name`` > the rex.config backend; (found, value) and the origin noted."""
        if given_set:
            self.src[key] = f"flag --{key}"
            return True, given
        if self.env.get(env_name):
            self.src[key] = f"env {env_name}"
            return True, self.env[env_name]
        if key in self.file:
            value, self.src[key] = self.file[key]
            return True, value
        return False, None


def _pick_provider(s: _Sources, provider: Optional[str]) -> str:
    found, provider = s.layered("provider", provider, bool(provider), "AI_REX_PROVIDER")
    if not found:
        provider, s.src["provider"] = "auto", "default"
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r} (use auto, openai, anthropic or gemini)")
    return provider


def _given_base_url(s: _Sources, base_url: Optional[str], port: Optional[int]) -> Optional[str]:
    """The base URL from a flag, the environment or the file (None = not given); origin noted."""
    env = s.env
    if base_url is not None:
        s.src["base_url"] = "flag --base-url"
    elif port is not None:
        s.src["base_url"] = "flag --port"
    elif env.get("AI_REX_BASE_URL"):
        base_url, s.src["base_url"] = env["AI_REX_BASE_URL"], "env AI_REX_BASE_URL"
    elif env.get("LITELLM_BASE_URL"):
        base_url, s.src["base_url"] = env["LITELLM_BASE_URL"], "env LITELLM_BASE_URL"
    elif (env.get("AI_REX_PORT") or "").isdigit():
        s.src["base_url"] = "env AI_REX_PORT"
    elif "base_url" in s.file:
        base_url, s.src["base_url"] = s.file["base_url"]
    if base_url is not None and s.src.get("base_url", "").startswith(("flag --base-url", "env ")):
        if not base_url.startswith(("http://", "https://")):  # NOSONAR S5332 - scheme check of a user-given URL (loopback gateways use http)
            raise ValueError(f"base URL from {s.src['base_url']} must start with http:// or https:// (got {base_url!r})")
    return base_url


def _default_base_url(s: _Sources, provider: str, kind: str, base_url: Optional[str],
                      port: Optional[int]) -> Optional[str]:
    bare_gemini = base_url is None or (_is_gemini_host(base_url) and not urlparse(base_url).path.strip("/"))
    if provider == "gemini" and port is None and bare_gemini:
        # the old native form (bare host) and no URL at all both mean Google's OpenAI-compatible endpoint
        base_url, s.src["base_url"] = GEMINI_OPENAI_URL, "default for gemini (OpenAI-compatible endpoint)"
    elif kind in PUBLIC_URL and base_url is None and port is None:
        base_url, s.src["base_url"] = PUBLIC_URL[kind], f"default for {kind}"
    return base_url


def _named_key(s: _Sources, name: str, missing: str, origin: str) -> Optional[str]:
    """The key in variable ``name`` only; ``missing`` is the error when it is unset (strict mode)."""
    key = s.env.get(name)
    if not key and s.strict:
        raise ValueError(missing)
    s.src["api_key"] = f"{'set' if key else 'missing'} ({origin})"
    return key


def _explicit_key(s: _Sources, api_key: Optional[str], api_key_env: Optional[str]) -> Optional[str]:
    if api_key:
        s.src["api_key"] = "set (argument)"
        return api_key
    if api_key_env:
        return _named_key(s, api_key_env, f"environment variable {api_key_env} is not set",
                          f"flag --api-key-env {api_key_env}")
    if "api_key_env" in s.file:
        # Key isolation: a backend that names its variable gets only that one, never AI_REX_API_KEY.
        name, where = s.file["api_key_env"]
        return _named_key(s, name, f"environment variable {name} is not set (api_key_env, {where})",
                          f"env {name}, named in {where}")
    if s.env.get("AI_REX_API_KEY"):
        s.src["api_key"] = "set (env AI_REX_API_KEY)"
        return s.env["AI_REX_API_KEY"]
    return None


def _provider_key(s: _Sources, kind: str, gemini: bool) -> Optional[str]:
    """The provider's own key variable(s), then ``LITELLM_API_KEY``; None (noted as missing) otherwise."""
    for var in (*(GEMINI_KEY_ENVS if gemini else (KEY_ENV.get(kind, ""),)), "LITELLM_API_KEY"):
        if var and s.env.get(var):
            s.src["api_key"] = f"set (env {var})"
            return s.env[var]
    s.src["api_key"] = "missing (none sent; fine for a local gateway)"
    return None


def _pick_key(s: _Sources, api_key: Optional[str], api_key_env: Optional[str], kind: str,
              gemini: bool) -> Optional[str]:
    key = _explicit_key(s, api_key, api_key_env)
    if not key and "api_key" not in s.src:
        key = _provider_key(s, kind, gemini)
    if (kind != "openai" or gemini) and not key:
        need = " or ".join(GEMINI_KEY_ENVS) if gemini else KEY_ENV[kind]
        name = "gemini" if gemini else kind
        if s.strict:
            raise ValueError(f"provider {name} needs an API key: set {need} (or use --api-key-env NAME)")
        s.src["api_key"] = f"missing (provider {name} needs one: {need} or api_key_env)"
    return key


def resolve_endpoint(model: Optional[str] = None, port: Optional[int] = None, base_url: Optional[str] = None,
                     api_key: Optional[str] = None, provider: Optional[str] = None,
                     api_key_env: Optional[str] = None, timeout: Optional[float] = None,
                     environ: Optional[Mapping[str, str]] = None,
                     file: Optional[Mapping[str, tuple[Any, str]]] = None,
                     origins: Optional[dict[str, str]] = None, strict: bool = True) -> dict:
    """Endpoint settings: flag/argument > environment > ``file`` (the chosen rex.config backend) > default.

    ``file`` maps provider, base_url, model, api_key_env, timeout to (value, origin text). ``origins``, when given,
    is filled with where each value came from. ``strict=False`` reports a missing key instead of raising (for
    ``--show-config``); the key value itself is never put into ``origins``.
    """
    s = _Sources(os.environ if environ is None else environ, dict(file or {}), strict)
    provider = _pick_provider(s, provider)
    base_url = _given_base_url(s, base_url, port)
    kind = detect_provider(provider, base_url)
    base_url = _default_base_url(s, provider, kind, base_url, port)
    gemini = provider == "gemini"
    if port is None:
        raw = s.env.get("AI_REX_PORT")
        port = int(raw) if raw and raw.isdigit() else DEFAULT_PORT
    s.src.setdefault("base_url", "default")
    key = _pick_key(s, api_key, api_key_env, kind, gemini)
    found, model = s.layered("model", model, bool(model), "AI_REX_MODEL")
    if not found:
        model, s.src["model"] = GEMINI_MODEL if gemini else PUBLIC_MODEL.get(kind, DEFAULT_MODEL), "default"
    _, raw_timeout = s.layered("timeout", timeout, timeout is not None, "AI_REX_TIMEOUT")
    out = {
        "model": model,
        "base_url": base_url or f"http://127.0.0.1:{port}",
        "api_key": key or NO_KEY,
        "provider": kind,
    }
    if raw_timeout:
        out["timeout"] = float(raw_timeout)
    if origins is not None:
        origins.update(s.src)
    return out


def env_config(model: Optional[str] = None, port: Optional[int] = None, base_url: Optional[str] = None,
               api_key: Optional[str] = None, provider: Optional[str] = None,
               api_key_env: Optional[str] = None, timeout: Optional[float] = None,
               file: Optional[Mapping[str, tuple[Any, str]]] = None,
               origins: Optional[dict[str, str]] = None, strict: bool = True) -> Config:
    """A ``Config`` from arguments, the process environment, the chosen rex.config backend (``file``) and defaults.

    No other file is read (no YAML config, no .env). A generic ``AI_REX_LITELLM__<KEY>`` variable is an
    environment setting too and so beats ``file`` and the defaults.
    """
    data: dict = Config._apply_env_overrides({})
    lite = data.setdefault("liteLLM", {})
    explicit = {"model": model, "base_url": base_url or port, "api_key": api_key or api_key_env,
                "provider": provider, "timeout": timeout}
    src: dict[str, str] = {}
    for key, value in resolve_endpoint(model, port, base_url, api_key, provider, api_key_env, timeout,
                                       file=file, origins=src, strict=strict).items():
        if explicit.get(key) or key not in lite:
            lite[key] = value
        else:
            src[key] = "set (env AI_REX_LITELLM__API_KEY)" if key == "api_key" else f"env AI_REX_LITELLM__{key.upper()}"
    fv = file or {}
    if "max_tokens" in lite:
        src["max_tokens"] = "env AI_REX_LITELLM__MAX_TOKENS"
    elif os.environ.get("AI_REX_MAX_TOKENS"):
        src["max_tokens"] = "env AI_REX_MAX_TOKENS"
    elif "max_tokens" in fv:
        lite["max_tokens"], src["max_tokens"] = fv["max_tokens"]
    agent: Any = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    if agent.get("context_window"):
        src["context_window"] = "env AI_REX_AGENT__CONTEXT_WINDOW"
    elif "context_window" in fv:
        # The value belongs to the model of that backend; a different model (flag / env) must not inherit it.
        file_model = fv["model"][0] if "model" in fv else None
        if file_model is None or file_model == lite.get("model"):
            value, src["context_window"] = fv["context_window"]
            data.setdefault("models", {})[lite["model"]] = {"context_window": value}
    if origins is not None:
        origins.update(src)
    return Config(data, {})  # no YAML file here: a yaml-only key (permissions.sandbox_auto_bash) is never set
