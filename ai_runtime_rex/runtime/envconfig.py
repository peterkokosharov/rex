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
from typing import Any, Optional
from urllib.parse import urlparse

from runtimelib.config import Config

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
    env = os.environ if environ is None else environ
    fv = dict(file or {})
    src: dict[str, str] = {}

    if provider:
        src["provider"] = "flag --provider"
    elif env.get("AI_REX_PROVIDER"):
        provider, src["provider"] = env["AI_REX_PROVIDER"], "env AI_REX_PROVIDER"
    elif "provider" in fv:
        provider, src["provider"] = fv["provider"]
    else:
        provider, src["provider"] = "auto", "default"
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r} (use auto, openai, anthropic or gemini)")

    if base_url is not None:
        src["base_url"] = "flag --base-url"
    elif port is not None:
        src["base_url"] = "flag --port"
    elif env.get("AI_REX_BASE_URL"):
        base_url, src["base_url"] = env["AI_REX_BASE_URL"], "env AI_REX_BASE_URL"
    elif env.get("LITELLM_BASE_URL"):
        base_url, src["base_url"] = env["LITELLM_BASE_URL"], "env LITELLM_BASE_URL"
    elif (env.get("AI_REX_PORT") or "").isdigit():
        src["base_url"] = "env AI_REX_PORT"
    elif "base_url" in fv:
        base_url, src["base_url"] = fv["base_url"]
    if base_url is not None and src.get("base_url", "").startswith(("flag --base-url", "env ")):
        if not base_url.startswith(("http://", "https://")):  # NOSONAR S5332 - scheme check of a user-given URL (loopback gateways use http)
            raise ValueError(f"base URL from {src['base_url']} must start with http:// or https:// (got {base_url!r})")
    kind = detect_provider(provider, base_url)
    gemini = provider == "gemini"
    if gemini and port is None and (base_url is None or (_is_gemini_host(base_url) and not urlparse(base_url).path.strip("/"))):
        # the old native form (bare host) and no URL at all both mean Google's OpenAI-compatible endpoint
        base_url, src["base_url"] = GEMINI_OPENAI_URL, "default for gemini (OpenAI-compatible endpoint)"
    elif kind in PUBLIC_URL and base_url is None and port is None:
        base_url, src["base_url"] = PUBLIC_URL[kind], f"default for {kind}"
    if port is None:
        raw = env.get("AI_REX_PORT")
        port = int(raw) if raw and raw.isdigit() else DEFAULT_PORT
    src.setdefault("base_url", "default")

    key = None
    if api_key:
        key, src["api_key"] = api_key, "set (argument)"
    elif api_key_env:
        key = env.get(api_key_env)
        if not key and strict:
            raise ValueError(f"environment variable {api_key_env} is not set")
        src["api_key"] = f"{'set' if key else 'missing'} (flag --api-key-env {api_key_env})"
    elif "api_key_env" in fv:
        # Key isolation: a backend that names its variable gets only that one, never AI_REX_API_KEY.
        name, where = fv["api_key_env"]
        key = env.get(name)
        if not key and strict:
            raise ValueError(f"environment variable {name} is not set (api_key_env, {where})")
        src["api_key"] = f"{'set' if key else 'missing'} (env {name}, named in {where})"
    elif env.get("AI_REX_API_KEY"):
        key, src["api_key"] = env["AI_REX_API_KEY"], "set (env AI_REX_API_KEY)"
    if not key and "api_key" not in src:
        for var in (*(GEMINI_KEY_ENVS if gemini else (KEY_ENV.get(kind, ""),)), "LITELLM_API_KEY"):
            if var and env.get(var):
                key, src["api_key"] = env[var], f"set (env {var})"
                break
        else:
            src["api_key"] = "missing (none sent; fine for a local gateway)"
    if (kind != "openai" or gemini) and not key:
        need = " or ".join(GEMINI_KEY_ENVS) if gemini else KEY_ENV[kind]
        name = "gemini" if gemini else kind
        if strict:
            raise ValueError(f"provider {name} needs an API key: set {need} (or use --api-key-env NAME)")
        src["api_key"] = f"missing (provider {name} needs one: {need} or api_key_env)"

    if model:
        src["model"] = "flag --model"
    elif env.get("AI_REX_MODEL"):
        model, src["model"] = env["AI_REX_MODEL"], "env AI_REX_MODEL"
    elif "model" in fv:
        model, src["model"] = fv["model"]
    else:
        model, src["model"] = GEMINI_MODEL if gemini else PUBLIC_MODEL.get(kind, DEFAULT_MODEL), "default"

    raw_timeout: Any = None
    if timeout is not None:
        raw_timeout, src["timeout"] = timeout, "flag --timeout"
    elif env.get("AI_REX_TIMEOUT"):
        raw_timeout, src["timeout"] = env["AI_REX_TIMEOUT"], "env AI_REX_TIMEOUT"
    elif "timeout" in fv:
        raw_timeout, src["timeout"] = fv["timeout"]
    out = {
        "model": model,
        "base_url": base_url or f"http://127.0.0.1:{port}",
        "api_key": key or NO_KEY,
        "provider": kind,
    }
    if raw_timeout:
        out["timeout"] = float(raw_timeout)
    if origins is not None:
        origins.update(src)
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
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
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
    return Config(data)
