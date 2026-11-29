# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib public API snapshots (rexlib design section 5, R10; started empty in step S1).

PROMISED is the 1.0 stability promise: ``rexlib.__all__`` (core and gateway tiers). UNSTABLE_0X lists the 0.x
names (agent tier, app kit, bridges) as ``module:name``: a change there is visible here but allowed in any minor
release. A 0.x name must never be re-exported from ``rexlib``. Each move step adds its names to the matching
snapshot in the same commit; the signature snapshots of ``run``, ``OpenAIChat``, ``Gateway`` and ``Storage`` join
when those names exist (steps S4, S6, G2, DB1).
"""

from __future__ import annotations

import dataclasses
import importlib

import rexlib

PROMISED: tuple[str, ...] = ("ChatCompletion", "ChatCompletionChunk", "ChatMessage", "Tool", "ToolCall", "ToolRegistry",
                             "ToolResult", "ToolSchema", "Usage", "function_tool")
UNSTABLE_0X: tuple[str, ...] = ()
# Field names and order of every promised dataclass (positional construction depends on the order).
FIELDS: dict[str, tuple[str, ...]] = {
    "ChatCompletion": ("id", "model", "choices", "created", "object", "usage"),
    "ChatCompletionChunk": ("id", "model", "choices", "created", "object", "error", "usage"),
    "ChatMessage": ("role", "content", "tool_calls", "tool_call_id"),
    "ToolCall": ("id", "type", "function", "index"),
    "ToolResult": ("tool_name", "success", "result", "error"),
    "ToolSchema": ("name", "description", "parameters"),
    "Usage": ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"),
}


def test_promised_snapshot():
    assert tuple(rexlib.__all__) == PROMISED, "rexlib.__all__ changed: update PROMISED on purpose (SemVer!)"
    assert list(rexlib.__all__) == sorted(rexlib.__all__)


def test_every_promised_name_resolves():
    for name in PROMISED:
        assert getattr(rexlib, name) is not None, name


def test_promised_dataclass_fields_snapshot():
    found = {name: tuple(f.name for f in dataclasses.fields(obj)) for name in PROMISED
             if dataclasses.is_dataclass(obj := getattr(rexlib, name))}
    assert found == FIELDS, "fields of a promised dataclass changed: update FIELDS on purpose (SemVer!)"


def test_unstable_names_resolve_by_module_and_are_not_reexported():
    for entry in UNSTABLE_0X:
        module, name = entry.split(":")
        assert getattr(importlib.import_module(module), name) is not None, entry
        assert name not in rexlib.__all__, f"0.x name {name} re-exported from rexlib (R10)"
        doc = importlib.import_module(module).__doc__ or ""
        assert doc.startswith("Unstable (0.x)"), f"{module} docstring must start 'Unstable (0.x)'"
