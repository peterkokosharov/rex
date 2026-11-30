# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""rexlib: stdlib-only building blocks for AI apps.

``import rexlib`` loads nothing else: public names are re-exported lazily through ``__getattr__`` from the
sub-module listed for them in ``_EXPORTS``; the ``TYPE_CHECKING`` block gives type checkers the same names.
``__all__`` is the stability promise of 1.0 (core and gateway tiers); the 0.x parts (agent tier, app kit,
bridges) are reachable only by module name and are never listed here.
"""

from __future__ import annotations

import importlib
from types import MappingProxyType

TYPE_CHECKING = False  # True for type checkers; not imported from typing, so `import rexlib` loads no other module
if TYPE_CHECKING:  # static types for the lazy names below; never runs (tests/test_rexlib_typed_exports.py)
    # "X as X" marks an explicit re-export for strict type checkers (no implicit re-export).
    from rexlib.container import Container as Container, ContainerError as ContainerError
    from rexlib.container import detect_container as detect_container
    from rexlib.gateway import PRESETS as PRESETS, CostCapExceeded as CostCapExceeded, Gateway as Gateway
    from rexlib.gateway import GatewayConfig as GatewayConfig, GatewayOptions as GatewayOptions, Price as Price
    from rexlib.gateway import AuditEvent as AuditEvent, AuditSink as AuditSink, CostMeter as CostMeter
    from rexlib.gateway import JsonlAuditSink as JsonlAuditSink, LoggingAuditSink as LoggingAuditSink
    from rexlib.gateway import ModelPrices as ModelPrices, StorageAuditSink as StorageAuditSink
    from rexlib.gateway import StreamInterrupted as StreamInterrupted
    from rexlib.gateway import ConfigError as ConfigError, LedgerError as LedgerError, Preset as Preset
    from rexlib.loop import Decision as Decision, Limits as Limits, LoopHooks as LoopHooks
    from rexlib.loop import RunOptions as RunOptions, RunResult as RunResult, RunStatus as RunStatus, Stop as Stop
    from rexlib.loop import ToolDecision as ToolDecision, ToolPolicy as ToolPolicy, run as run
    from rexlib.messages import ChatCompletion as ChatCompletion, ChatCompletionChunk as ChatCompletionChunk
    from rexlib.messages import ChatMessage as ChatMessage, ToolCall as ToolCall, Usage as Usage
    from rexlib.providers import ChatRequest as ChatRequest, Provider as Provider, ProviderError as ProviderError
    from rexlib.providers.anthropic import AnthropicMessages as AnthropicMessages
    from rexlib.providers.openai import OpenAIChat as OpenAIChat
    from rexlib.storage import SqliteStorage as SqliteStorage, Storage as Storage, open_storage as open_storage
    from rexlib.storage import StorageError as StorageError
    from rexlib.tools import Tool as Tool, ToolRegistry as ToolRegistry, ToolResult as ToolResult
    from rexlib.tools import ToolSchema as ToolSchema, function_tool as function_tool

__version__ = "0.9.0a1"

# public name -> sub-module that defines it
_EXPORTS: MappingProxyType[str, str] = MappingProxyType({
    **dict.fromkeys(("ChatCompletion", "ChatCompletionChunk", "ChatMessage", "ToolCall", "Usage"), "rexlib.messages"),
    **dict.fromkeys(("Tool", "ToolRegistry", "ToolResult", "ToolSchema", "function_tool"), "rexlib.tools"),
    **dict.fromkeys(("ChatRequest", "Provider", "ProviderError"), "rexlib.providers"),
    "OpenAIChat": "rexlib.providers.openai",
    "AnthropicMessages": "rexlib.providers.anthropic",
    **dict.fromkeys(("Decision", "Limits", "LoopHooks", "RunOptions", "RunResult", "RunStatus", "Stop", "ToolDecision",
                     "ToolPolicy", "run"), "rexlib.loop"),
    **dict.fromkeys(("SqliteStorage", "Storage", "StorageError", "open_storage"), "rexlib.storage"),
    **dict.fromkeys(("Container", "ContainerError", "detect_container"), "rexlib.container"),
    **dict.fromkeys(("AuditEvent", "AuditSink", "ConfigError", "CostCapExceeded", "CostMeter", "Gateway",
                     "GatewayConfig", "GatewayOptions", "JsonlAuditSink", "LedgerError", "LoggingAuditSink",
                     "ModelPrices", "PRESETS", "Preset", "Price", "StorageAuditSink", "StreamInterrupted"),
                    "rexlib.gateway"),
})

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> object:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'rexlib' has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value  # resolve once
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
