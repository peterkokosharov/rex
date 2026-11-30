# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The model gateway tier (rexlib design 2.1): model classes with free names, fallback, costs, audit.

Steps G1 (configuration, presets) and G2 (router, fallback, cooldown, daily caps, cost records).

    config = GatewayConfig.from_toml("gateway.toml")        # or GatewayConfig.from_dict({...})
    config.classes["large"].models                           # ("sonnet", "gpt"): primary first
    gateway = Gateway(config, GatewayOptions(storage=open_storage("sqlite:///~/.rex/rex.db")))
    gateway.complete("large", ChatRequest([ChatMessage.user("hi")]))   # first healthy model, fallback
    rexlib.run(gateway.provider("large"), messages)          # a Provider bound to a target

- ``GatewayConfig``: ``models`` (``ModelConfig``), ``classes`` (``ClassConfig``), ``timezone``, ``cooldown``,
  ``connect_timeout``, ``read_timeout``; strict keys, ``from_dict`` / ``from_toml``, ``targets()``.
- ``PRESETS`` (read-only ``name -> Preset``): ``anthropic``, ``openai``, ``openrouter``, ``gemini``, ``nvidia``,
  ``ollama``, ``kiko``, ``cgw``; an app passes an extended table as ``presets=``.
- ``ConfigError`` (a ``ValueError``): the place of the problem, never a key.
- ``Gateway(config, options=None)``: ``complete(target, request)``, ``provider(target)``, ``targets()``,
  ``healthy(model_id)``, ``spent_today(class_name)``, ``close()`` (a context manager); ``GatewayOptions``
  (``storage``, ``clock``, ``monotonic``, ``env``, ``providers``, ``http_backend``, ``notice``);
  ``CostCapExceeded`` (a ``ProviderError`` of kind ``cost_cap``); ``LedgerError`` (kind ``storage``, the paid
  answer in ``completion``); ``cost_usd(price, usage)``, ``day_bounds(now, tz)``.

The ``CostMeter``, price table per class and audit events (G3) and streaming (ST2) follow. This tier imports the
core tier (and later ``kikolib``), never the agent tier.
"""

from .config import (CACHE_READ_FACTOR, CACHE_WRITE_FACTOR, ClassConfig, ConfigError, GatewayConfig, ModelConfig,
                     Price, resolve_timezone)
from .costs import CostCapExceeded, LedgerError, cost_usd, day_bounds
from .presets import PRESETS, PROVIDERS, Preset
from .router import Gateway, GatewayOptions

__all__ = ["CACHE_READ_FACTOR", "CACHE_WRITE_FACTOR", "PRESETS", "PROVIDERS", "ClassConfig", "ConfigError",
           "CostCapExceeded", "Gateway", "GatewayConfig", "GatewayOptions", "LedgerError", "ModelConfig", "Preset",
           "Price",
           "cost_usd", "day_bounds", "resolve_timezone"]
