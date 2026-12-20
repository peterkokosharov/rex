# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Glob matching for permission rules (split out of ``rules.py``; ``rules`` re-exports the names)."""

from __future__ import annotations

import os
import re


def _glob_to_regex(glob: str, *, path: bool) -> re.Pattern[str]:
    """Translate a glob to a regex. ``path`` mode: ``*`` stops at ``/``, ``**`` crosses it."""
    out: list[str] = []
    i, n = 0, len(glob)
    while i < n:
        c = glob[i]
        if c == "*" and path and glob.startswith("**", i):
            slash = glob.startswith("**/", i)
            out.append("(?:.*/)?" if slash else ".*")
            i += 3 if slash else 2
            continue
        if c == "*":
            out.append("[^/]*" if path else ".*")
        elif c == "?":
            out.append("[^/]" if path else ".")
        elif c == "[":
            piece, i = _glob_bracket(glob, i)
            out.append(piece)
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out), re.DOTALL)


def _glob_bracket(glob: str, i: int) -> tuple[str, int]:
    """Regex for the ``[...]`` class starting at ``glob[i]`` and the index of its ``]`` (a lone ``[`` is literal)."""
    n = len(glob)
    j = i + 1
    if j < n and glob[j] in "!^":
        j += 1
    if j < n and glob[j] == "]":
        j += 1
    while j < n and glob[j] != "]":
        j += 1
    if j >= n:
        return re.escape("["), i
    body = glob[i + 1:j]
    if body[:1] in "!^":
        body = "^" + body[1:]
    body = body.replace("\\", "\\\\").replace("[", "\\[")
    return "[" + body + "]", j


def _glob_match(glob: str, text: str, *, path: bool) -> bool:
    if path and os.name == "nt":
        glob, text = glob.lower(), text.lower()
    return _glob_to_regex(glob, path=path).fullmatch(text) is not None


def _cmd_match(glob: str, text: str) -> bool:
    """Command/op match: a trailing ``" *"`` also matches the bare command."""
    if _glob_match(glob, text, path=False):
        return True
    return glob.endswith(" *") and _glob_match(glob[:-2], text, path=False)


def escape_glob(text: str) -> str:
    """Make ``text`` match itself literally in a rule spec."""
    return re.sub(r"([*?\[])", r"[\1]", text)
