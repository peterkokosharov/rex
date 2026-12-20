# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

r"""Limits for a model-supplied regex (review 2026-11-30 #7). Python's ``re`` cannot be interrupted, so the
defence is to refuse the usual catastrophic shapes up front, cap the pattern and the searched line length and
stop a grep after a deadline (checked per line). Best effort, not a proof: a hostile pattern can still be slow.

Rule of thumb: a group repeated without bound is dangerous when its body can match the same text in more than one
way at its START: the first item that can start an iteration is itself repeated without bound and no different
mandatory item pins it (``(a+)+``, ``(a+b*)+``, ``(.*a)+``, ``(a+a)+``), a group that only wraps one item hides
nothing (``((a+))+``), or alternatives overlap (``(a|aa)+``, ``(.|a)*``). Also refused: three or more neighbouring
unbounded repeats of one atom (``a*a*a*b``). Accepted: ``([A-Z][a-z]+)+``, ``(\s+\w+)*``, ``(,\s*\w+)*``, ``(/[^/]+)+``,
``(foo|foobar)+``. This is a heuristic (best effort): it can refuse a harmless pattern and miss a hostile one."""

from __future__ import annotations

import re
from typing import Any

MAX_PATTERN_CHARS = 500
LINE_LIMIT = 2000        # characters of a line that are searched
DEADLINE_SECONDS = 30.0  # one grep call, checked on every line searched

_QUANT = re.compile(r"(?:[+*?]|\{\d*,?\d*\})[?+]?")
_UNBOUNDED = re.compile(r"(?:[+*]|\{\d+,\})[?+]?")
_WIDE_ATOMS = (".", "\\S")  # atoms that also match most of what follows them (a class "[^..]" too)


def _class_end(p: str, i: int) -> int:
    """Index just after the ``[...]`` class that starts at ``p[i]``."""
    j = i + 2 if p.startswith("^", i + 1) else i + 1
    if p.startswith("]", j):  # a leading "]" is a literal member
        j += 1
    while j < len(p) and p[j] != "]":
        j += 2 if p[j] == "\\" else 1
    return min(j + 1, len(p))


def _group_end(p: str, i: int) -> int:
    """Index just after the ``(...)`` group that starts at ``p[i]``."""
    depth, j = 0, i
    while j < len(p):
        if p[j] == "\\":
            j += 1
        elif p[j] == "[":
            j = _class_end(p, j) - 1
        elif p[j] == "(":
            depth += 1
        elif p[j] == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return len(p)


def _atom_end(p: str, i: int) -> int:
    """Index just after the atom (escape, class, group or character) that starts at ``p[i]``."""
    if p[i] == "\\":
        return min(i + 2, len(p))
    if p[i] == "[":
        return _class_end(p, i)
    if p[i] == "(":
        return _group_end(p, i)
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


_PLAIN = re.compile(r"[A-Za-z0-9 _,;:/<>=@#%&'\"~!-]+")


def _overlapping(branches: list[str]) -> bool:
    """Two alternatives that can match the same text in more than one way when repeated: equal, a wide one, or
    ``x`` a prefix of ``y`` such that what is left of ``y`` can start (or be started by) an alternative
    (``a|aa``: yes; ``foo|foobar``: no, ``bar`` starts no alternative)."""
    for x in branches:
        if _wide(x) or branches.count(x) > 1:
            return True
        for y in branches:
            if y == x or not y.startswith(x):
                continue
            rest = y[len(x):]
            if not (_PLAIN.fullmatch(x) and _PLAIN.fullmatch(y)):
                return True  # not plain text: assume the worst
            if any(z.startswith(rest) or rest.startswith(z) for z in branches if z):
                return True
    return False


def _optional(q: str) -> bool:
    """The quantifier lets the atom match zero times."""
    return q[:1] in ("*", "?") or q.startswith("{0") or q.startswith("{,")


def _same(a: str, b: str) -> bool:
    return a == b or _wide(a) or _wide(b)


def _pinned_by_excluded(atom: str, following: list[tuple[str, str]]) -> bool:
    """A negated class ``[^,]`` followed by the mandatory literal it excludes (``,``) cannot run past it: the
    literal ends every run, so ``([^,]+,)*`` splits the text only one way."""
    if not atom.startswith("[^") or not following:
        return False
    nxt, q = following[0]
    lit = nxt[1:] if len(nxt) == 2 and nxt[0] == "\\" else nxt
    members = atom[2:-1]
    return (len(lit) == 1 and q in ("", "+") and lit.isascii() and not lit.isalnum() and lit in members
            and "-" not in members and "\\" not in members)


def _bad_branch(branch: str) -> bool:
    r"""Can the body of a repeated group match the same text in more than one way at its START?

    That is when the first item that can start an iteration (leading optional items are skipped) is repeated
    without bound and the iteration does not need a different mandatory item right after it. ``a+``, ``a+b*``,
    ``.*a``, ``a+a`` are bad; ``[A-Z][a-z]+``, ``\s+\w+``, ``,\s*\w+``, ``\.\w+``, ``/[^/]+`` are fine."""
    toks = _tokens(branch)
    skipped: list[str] = []  # optional items before the first mandatory one
    for k, (atom, q) in enumerate(toks):
        if _UNBOUNDED.fullmatch(q):
            if not skipped and _pinned_by_excluded(atom, toks[k + 1:]):
                return False
            if _wide(atom) or any(_same(atom, a) for a in skipped):
                return True
            for atom2, q2 in toks[k + 1:]:
                if _same(atom, atom2):
                    return True
                if not _optional(q2):
                    return False  # a different mandatory item pins the end of the run
            return True  # nothing mandatory follows: the run can be cut at any point
        if not _optional(q):
            return False
        skipped.append(atom)
    return False


def _bad_body(body: str) -> bool:
    """Can a repeat of a group with this ``body`` backtrack exponentially? Groups that only wrap one item are
    looked through (``((a+))+``)."""
    if body.startswith("?:"):
        body = body[2:]
    elif body.startswith("?P<") and ">" in body:
        body = body[body.index(">") + 1:]
    branches = _branches(body)
    if len(branches) > 1 and _overlapping(branches):
        return True
    for b in branches:
        toks = _tokens(b)
        if len(toks) == 1 and toks[0][0].startswith("("):
            atom, q = toks[0]
            if _UNBOUNDED.fullmatch(q) or _bad_body(atom[1:-1]):
                return True
    return any(_bad_branch(b) for b in branches)


def _adjacent_repeats(body: str) -> bool:
    """Three or more neighbouring unbounded repeats of the same atom (``a*a*a*b``): polynomial blow-up."""
    run, last = 0, None
    for atom, q in _tokens(body):
        if _UNBOUNDED.fullmatch(q) and atom == last:
            run += 1
        else:
            run = 1 if _UNBOUNDED.fullmatch(q) else 0
        last = atom if run else None
        if run >= 3:
            return True
    return False


def _nested_repeat(pattern: str) -> bool:
    """True when a group that is itself repeated without bound has a body that can backtrack exponentially."""
    stack: list[int] = []
    i = 0
    if _adjacent_repeats(pattern):
        return True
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
            if _adjacent_repeats(pattern[start + 1:i]):
                return True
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
