# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The model gateway tier (rexlib design 2.1): model classes with free names, fallback, costs, audit.

Steps G1 (configuration, presets), G2 (router, fallback, cooldown, daily caps, cost records) and G3 (price
table, cost meter, audit events and sinks).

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

- ``ModelPrices`` (``from_config``, ``price(name)``, ``cost(usage, model)``, ``for_target(target) ->
  TargetPrice``): one price per model id and one per class at its highest member price, for the loop's cost
  limit (``RunOptions.prices``); ``Gateway.prices`` is the gateway's own table.
- ``CostMeter(storage, *, clock, timezone)``: ``charge``, ``record``, ``spent``, ``day``, ``check``;
  ``Gateway.meter`` is the gateway's own meter.
- ``AuditEvent`` (one per attempt, kind ``gateway.call``, never prompts, answers or keys), ``AuditSink`` (any
  callable taking an event), ``StorageAuditSink``, ``JsonlAuditSink``, ``LoggingAuditSink``;
  ``GatewayOptions.audit`` and ``audit_extra``.

Streaming (ST2) follows. This tier imports the core tier (and later ``kikolib``), never the agent tier.
"""

from .audit import GATEWAY_CALL, AuditEvent, AuditSink, JsonlAuditSink, LoggingAuditSink, StorageAuditSink
from .config import (CACHE_READ_FACTOR, CACHE_WRITE_FACTOR, ClassConfig, ConfigError, GatewayConfig, ModelConfig,
                     Price, resolve_timezone)
from .costs import CostCapExceeded, CostMeter, LedgerError, cost_usd, day_bounds
from .presets import PRESETS, PROVIDERS, Preset
from .prices import ModelPrices, TargetPrice
from .router import Gateway, GatewayOptions

__all__ = ["CACHE_READ_FACTOR", "CACHE_WRITE_FACTOR", "GATEWAY_CALL", "PRESETS", "PROVIDERS", "AuditEvent",
           "AuditSink", "ClassConfig", "ConfigError", "CostCapExceeded", "CostMeter", "Gateway", "GatewayConfig",
           "GatewayOptions", "JsonlAuditSink", "LedgerError", "LoggingAuditSink", "ModelConfig", "ModelPrices",
           "Preset", "Price", "StorageAuditSink", "TargetPrice", "cost_usd", "day_bounds", "resolve_timezone"]
