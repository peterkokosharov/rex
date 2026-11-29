# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The model gateway tier (rexlib design 2.1): model classes with free names, fallback, costs, audit.

Step G1 (this package so far): the configuration and the provider presets.

    config = GatewayConfig.from_toml("gateway.toml")        # or GatewayConfig.from_dict({...})
    config.classes["large"].models                           # ("sonnet", "gpt"): primary first
    config.models["sonnet"].price                            # Price(input=3.0, output=15.0, ...) or None

- ``GatewayConfig``: ``models`` (``ModelConfig``), ``classes`` (``ClassConfig``), ``timezone``, ``cooldown``,
  ``connect_timeout``, ``read_timeout``; strict keys, ``from_dict`` / ``from_toml``, ``targets()``.
- ``PRESETS`` (read-only ``name -> Preset``): ``anthropic``, ``openai``, ``openrouter``, ``gemini``, ``nvidia``,
  ``ollama``, ``kiko``, ``cgw``; an app passes an extended table as ``presets=``.
- ``ConfigError`` (a ``ValueError``): the place of the problem, never a key.

The router (``Gateway``, step G2), prices and the cost meter (G3) and streaming (ST2) follow. This tier imports
the core tier (and later ``kikolib``), never the agent tier.
"""

from .config import (CACHE_READ_FACTOR, CACHE_WRITE_FACTOR, ClassConfig, ConfigError, GatewayConfig, ModelConfig,
                     Price, resolve_timezone)
from .presets import PRESETS, PROVIDERS, Preset

__all__ = ["CACHE_READ_FACTOR", "CACHE_WRITE_FACTOR", "PRESETS", "PROVIDERS", "ClassConfig", "ConfigError",
           "GatewayConfig", "ModelConfig", "Preset", "Price", "resolve_timezone"]
