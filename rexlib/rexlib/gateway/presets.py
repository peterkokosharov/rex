# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Provider presets: the wire, base URL and key variable NAME of well-known endpoints (rexlib design 2.1).

A model entry names a preset (``preset = "openrouter"``) instead of spelling out ``provider``, ``base_url`` and
``key_env``; its own ``base_url`` / ``key_env`` still win. ``PRESETS`` is read-only (rexlib keeps no process-wide
state); an app adds its own presets by passing an extended table::

    presets = {**rexlib.gateway.PRESETS, "office": Preset("openai-compatible", "https://llm.example/v1", "OFFICE_KEY")}
    config = GatewayConfig.from_dict(data, presets=presets)

URL rule (``rexlib.wire.openai_chat.api_root``): a bare host gets ``/v1``; any other path is the API root
(Gemini's ``/v1beta/openai``). Local proxies carry no key variable; a model entry may name one (``key_env``).

Public sources, re-verified 2026-11-29 (rexlib step G1): Anthropic API overview (``https://api.anthropic.com``,
``POST /v1/messages``; ``ANTHROPIC_API_KEY`` is the SDKs' variable), OpenAI API reference
(``https://api.openai.com/v1``, ``$OPENAI_API_KEY`` in the examples), OpenRouter quickstart
(``https://openrouter.ai/api/v1``, ``OPENROUTER_API_KEY``), Gemini OpenAI compatibility
(``https://generativelanguage.googleapis.com/v1beta/openai/``, ``GEMINI_API_KEY``), NVIDIA NIM LLM API reference
(``https://integrate.api.nvidia.com/v1/chat/completions``; the page names no variable, ``NVIDIA_API_KEY`` is the
common convention), Ollama OpenAI compatibility (``http://localhost:11434/v1``, key ignored locally). ``kiko`` and
``cgw`` are rex's own local proxies (kiko on 127.0.0.1:4000, cgw ``scripts/claude_cli_gateway.py`` moved to
127.0.0.1:4100 when kiko holds 4000, as in rex's ``docs/CONNECTING-MODELS.md``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

ANTHROPIC = "anthropic"
OPENAI_COMPATIBLE = "openai-compatible"
FAKE = "fake"  # a scripted provider for tests (no URL, no key)
PROVIDERS = (ANTHROPIC, OPENAI_COMPATIBLE, FAKE)


@dataclass(frozen=True, slots=True)
class Preset:
    """Defaults for a model entry: ``provider`` (a name of ``PROVIDERS``), ``base_url``, ``key_env`` (the NAME of
    the environment variable holding the key, never the key; ``None`` = no key)."""

    provider: str
    base_url: str
    key_env: str | None = None


PRESETS: Mapping[str, Preset] = MappingProxyType({
    "anthropic": Preset(ANTHROPIC, "https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "openai": Preset(OPENAI_COMPATIBLE, "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "openrouter": Preset(OPENAI_COMPATIBLE, "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "gemini": Preset(OPENAI_COMPATIBLE, "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "nvidia": Preset(OPENAI_COMPATIBLE, "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "ollama": Preset(OPENAI_COMPATIBLE, "http://127.0.0.1:11434/v1"),
    "kiko": Preset(OPENAI_COMPATIBLE, "http://127.0.0.1:4000/v1"),
    "cgw": Preset(OPENAI_COMPATIBLE, "http://127.0.0.1:4100/v1"),
})
