# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Strict boolean settings: ``no`` / ``off`` must never be read as "true" (audit 2026-11-30, finding 10)."""

from __future__ import annotations

from typing import Any

_TRUE = ("true", "1", "yes", "on")
_FALSE = ("false", "0", "no", "off", "")


def parse_bool(value: Any, key: str, default: bool = False) -> bool:
    """``value`` as a boolean: real booleans, 0 / 1, and the strings true / 1 / yes / on and false / 0 / no / off
    (any case). ``None`` gives ``default``. Anything else raises ``ValueError`` naming ``key``."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"config {key}: {value!r} is not a boolean (use true or false)")
