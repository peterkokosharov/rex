# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Limits for a model-supplied regex (review 2026-11-30 #7). Python's ``re`` cannot be interrupted, so the
defence is to refuse the usual catastrophic shapes up front, cap the pattern and the searched line length and
stop a grep after a deadline between files. Best effort, not a proof: a hostile pattern can still be slow."""

from __future__ import annotations

import re
from typing import Any

MAX_PATTERN_CHARS = 500
LINE_LIMIT = 2000        # characters of a line that are searched
DEADLINE_SECONDS = 30.0  # one grep call, checked between files

# A group that holds a quantifier and is itself quantified: (a+)+  (a*)*  (a|aa)+  (.*a){5}
_NESTED = re.compile(r"\((?:[^()\\]|\\.)*(?:[+*]|\|)(?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d*,?\d*\})")


def compile_safe(pattern: str) -> Any:
    """``re.compile`` after the size and shape checks; raises ``ValueError`` with the reason."""
    if len(pattern) > MAX_PATTERN_CHARS:
        raise ValueError(f"regex too long ({len(pattern)} > {MAX_PATTERN_CHARS} characters)")
    if _NESTED.search(pattern):
        raise ValueError("regex refused: a quantified group that itself repeats can backtrack forever; "
                         "rewrite it without the nested repeat")
    return re.compile(pattern)
