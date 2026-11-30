# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Limits for a model-supplied regex (review 2026-11-30 #7). Python's ``re`` cannot be interrupted, so the
defence is to refuse the usual catastrophic shapes up front, cap the pattern and the searched line length and
stop a grep after a deadline between files. Best effort, not a proof: a hostile pattern can still be slow.

Refused: a repeated group whose body ends in an unbounded repeat or has one that is not followed by a different,
single atom (``(a+)+``, ``(a+b*)+``, ``(.*a)+``), and a repeated alternation with overlapping branches
(``(a|a)*``, ``(a|aa)+``, ``(.|a)*``). Accepted: ``(foo|bar)+``, ``(?:a|b)*c``, ``([a-z]+\\s)*$``."""

from __future__ import annotations

import re
from typing import Any

MAX_PATTERN_CHARS = 500
LINE_LIMIT = 2000        # characters of a line that are searched
DEADLINE_SECONDS = 30.0  # one grep call, checked between files

_QUANT = re.compile(r"(?:[+*?]|\{\d*,?\d*\})[?+]?")
_UNBOUNDED = re.compile(r"(?:[+*]|\{\d+,\})[?+]?")
_WIDE_ATOMS = (".", "\\S")  # atoms that also match most of what follows them (a class "[^..]" too)


def _atom_end(p: str, i: int) -> int:
    """Index just after the atom (escape, class, group or character) that starts at ``p[i]``."""
    if p[i] == "\\":
        return min(i + 2, len(p))
    if p[i] == "[":
        j = i + 2 if p.startswith("^", i + 1) else i + 1
        if p.startswith("]", j):  # a leading "]" is a literal member
            j += 1
        while j < len(p) and p[j] != "]":
            j += 2 if p[j] == "\\" else 1
        return min(j + 1, len(p))
    if p[i] == "(":
        depth, j = 0, i
        while j < len(p):
            if p[j] == "\\":
                j += 1
            elif p[j] == "[":
                j = _atom_end(p, j) - 1
            elif p[j] == "(":
                depth += 1
            elif p[j] == ")":
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        return len(p)
    return i + 1


def _tokens(body: str) -> list[tuple[str, str]]:
    """(atom, quantifier) pairs at the top level of ``body``."""
    out, i = [], 0
    while i < len(body):
        j = _atom_end(body, i)
        m = _QUANT.match(body, j)
        q = m.group(0) if m else ""
        out.append((body[i:j], q))
        i = j + len(q)
    return out


def _branches(body: str) -> list[str]:
    """The top-level alternatives of ``body``."""
    parts, cur, i = [], "", 0
    while i < len(body):
        j = _atom_end(body, i)
        if body[i] == "|":
            parts.append(cur)
            cur = ""
        else:
            cur += body[i:j]
        i = j
    return parts + [cur]


def _wide(atom: str) -> bool:
    return atom in _WIDE_ATOMS or atom.startswith("[^")


def _overlapping(branches: list[str]) -> bool:
    """Two alternatives that can match the same text: equal, or one a prefix of another, or a wide one."""
    for x in branches:
        if _wide(x) or branches.count(x) > 1:
            return True
        if any(y != x and y.startswith(x) for y in branches):
            return True
    return False


def _bad_branch(branch: str) -> bool:
    """An unbounded repeat inside a repeated group that is last, wide, or followed by a repeat / the same atom."""
    toks = _tokens(branch)
    for k, (atom, q) in enumerate(toks):
        if not _UNBOUNDED.fullmatch(q):
            continue
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if _wide(atom) or nxt is None or nxt[1] or nxt[0] == atom:
            return True
    return False


def _bad_body(body: str) -> bool:
    """Can a repeat of a group with this ``body`` backtrack exponentially?"""
    if body.startswith("?:"):
        body = body[2:]
    elif body.startswith("?P<") and ">" in body:
        body = body[body.index(">") + 1:]
    branches = _branches(body)
    if len(branches) > 1 and _overlapping(branches):
        return True
    return any(_bad_branch(b) for b in branches)


def _nested_repeat(pattern: str) -> bool:
    """True when a group that is itself repeated without bound has a body that can backtrack exponentially."""
    stack: list[int] = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            i = _atom_end(pattern, i)
            continue
        if c == "(":
            stack.append(i)
        elif c == ")" and stack:
            start = stack.pop()
            m = _QUANT.match(pattern, i + 1)
            if m and _UNBOUNDED.fullmatch(m.group(0)) and _bad_body(pattern[start + 1:i]):
                return True
        i += 1
    return False


def compile_safe(pattern: str) -> Any:
    """``re.compile`` after the size and shape checks; raises ``ValueError`` with the reason."""
    if len(pattern) > MAX_PATTERN_CHARS:
        raise ValueError(f"regex too long ({len(pattern)} > {MAX_PATTERN_CHARS} characters)")
    if _nested_repeat(pattern):
        raise ValueError("regex refused: a quantified group that itself repeats can backtrack forever; "
                         "rewrite it without the nested repeat")
    return re.compile(pattern)
