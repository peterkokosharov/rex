# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Masking of secret-looking values in free text and message data (rex web review M2): what a UI shows (tool
previews, diffs, history) and what a session file keeps. Names are judged by ``config.is_secret_key``."""

from __future__ import annotations

import re
from typing import Any

from .config import MASK, _mask_all, is_secret_key, mask_url_credentials

# NAME=value / NAME: value lines (also "export NAME=", a diff line's +/-/space marker) and "name": "value" in JSON.
_ASSIGN_RE = re.compile(r"(?m)^([+\- ]?[ \t]*(?:export[ \t]+)?)([A-Za-z_][A-Za-z0-9_.-]*)([ \t]*[=:][ \t]*)(\S.*)$")
_INLINE_RE = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z_][A-Za-z0-9_]*)=([^\s\"',;&|]+)")  # NAME=value inside a line
_JSON_PAIR_RE = re.compile(r'"([A-Za-z_][A-Za-z0-9_.-]*)"(\s*:\s*)"((?:[^"\\]|\\.)*)"')


def mask_text(text: str) -> str:
    """``text`` with the values of secret-looking assignments (``is_secret_key`` names) and URL credentials hidden;
    for what a UI shows or a session file keeps (tool results, diffs, chat text). A guard rail, not a guarantee."""
    if not isinstance(text, str) or not text:
        return text
    text = _ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + MASK
                          if is_secret_key(m.group(2)) else m.group(0), text)
    text = _INLINE_RE.sub(lambda m: m.group(1) + "=" + MASK if is_secret_key(m.group(1)) and m.group(2) != MASK
                          else m.group(0), text)
    text = _JSON_PAIR_RE.sub(lambda m: f'"{m.group(1)}"{m.group(2)}"{MASK}"' if is_secret_key(m.group(1))
                             else m.group(0), text)
    return mask_url_credentials(text)


def mask_deep(data: Any) -> Any:
    """A copy of ``data`` (dicts, lists, strings) with values under secret keys masked and every string through
    :func:`mask_text`."""
    if isinstance(data, dict):
        return {k: _mask_all(v) if is_secret_key(str(k)) else mask_deep(v) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_deep(v) for v in data]
    if isinstance(data, str):
        return mask_text(data)
    return data
