# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Version comparison on the numeric prefix (``1.8.0_432`` -> (1, 8, 0, 432))."""

from __future__ import annotations

import re


def parse_version(text: str | None) -> tuple[int, ...] | None:
    if not text:
        return None
    match = re.search(r"\d+(?:[._]\d+)*", text)
    return tuple(int(p) for p in re.split(r"[._]", match.group(0))) if match else None


def version_at_least(found: str | None, minimum: str | None) -> bool:
    """True when ``found`` >= ``minimum``; an unreadable ``found`` is never enough."""
    wanted = parse_version(minimum)
    if wanted is None:
        return True
    have = parse_version(found)
    if have is None:
        return False
    width = max(len(have), len(wanted))
    return have + (0,) * (width - len(have)) >= wanted + (0,) * (width - len(wanted))
