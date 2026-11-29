# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""rexlib: stdlib-only building blocks for AI apps.

``import rexlib`` loads nothing else: public names are re-exported lazily through ``__getattr__`` from the
sub-module listed for them in ``_EXPORTS``. ``__all__`` is the stability promise of 1.0 (core and gateway tiers);
the 0.x parts (agent tier, app kit, bridges) are reachable only by module name and are never listed here.
"""

from __future__ import annotations

import importlib
from types import MappingProxyType

__version__ = "0.9.0.dev0"

# public name -> sub-module that defines it
_EXPORTS: MappingProxyType[str, str] = MappingProxyType({
    **dict.fromkeys(("ChatCompletion", "ChatCompletionChunk", "ChatMessage", "ToolCall", "Usage"), "rexlib.messages"),
    **dict.fromkeys(("Tool", "ToolRegistry", "ToolResult", "ToolSchema", "function_tool"), "rexlib.tools"),
    **dict.fromkeys(("ChatRequest", "Provider", "ProviderError"), "rexlib.providers"),
    "OpenAIChat": "rexlib.providers.openai",
    "AnthropicMessages": "rexlib.providers.anthropic",
    **dict.fromkeys(("Decision", "Limits", "LoopHooks", "RunOptions", "RunResult", "RunStatus", "Stop", "ToolDecision",
                     "ToolPolicy", "run"), "rexlib.loop"),
    **dict.fromkeys(("SqliteStorage", "Storage", "open_storage"), "rexlib.storage"),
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
