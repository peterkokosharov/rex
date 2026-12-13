# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The structure of a command text, for the one-line summary of an approval card (see ``jsonl_card``).

A command is split into COMMAND-LEVEL segments at a newline, ``;``, ``&&``, ``||`` and ``&`` that are outside quotes;
a here-doc (``<<EOF ... EOF``) body belongs to the segment that opens it, so it counts as one segment. Pipes
(``|``) are counted too (``parts``) but do not split a pipeline. The counts are structural: they never depend on
what a summary happens to contain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEREDOC_RE = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
_TRIVIAL = frozenset({":", "true", "}", ")", "fi", "done", "esac"})


@dataclass
class Command:
    """``segments``: the non-empty command-level segments; ``parts``: segments plus pipes; ``lines`` / ``chars``:
    the size of the whole text."""

    segments: list[str] = field(default_factory=list)
    parts: int = 0
    lines: int = 1
    chars: int = 0


def _heredoc_end(text: str, i: int, pending: list[tuple[str, bool]], cur: list[str]) -> int:
    """Consume here-doc body lines from ``i`` (just after a newline) into ``cur`` until every pending terminator was
    seen; the index after the last terminator line."""
    n = len(text)
    while i < n and pending:
        j = text.find("\n", i)
        j = n if j < 0 else j
        line = text[i:j]
        cur.append("\n" + line)
        if line.strip("\t" if pending[0][1] else "") == pending[0][0]:
            pending.pop(0)
        i = j + 1
    return i


def _quote_step(text: str, i: int, quote: str, cur: list[str]) -> tuple[int, str]:
    """One character inside a quoted string: the next index and the quote that is still open."""
    ch = text[i]
    cur.append(ch)
    if ch == "\\" and quote == '"' and i + 1 < len(text):
        cur.append(text[i + 1])
        return i + 2, quote
    return i + 1, "" if ch == quote else quote


def analyse(text: str) -> Command:
    """The :class:`Command` structure of ``text`` (see the module docstring)."""
    segs: list[str] = []
    cur: list[str] = []
    pipes, quote, i, n = 0, "", 0, len(text)
    pending: list[tuple[str, bool]] = []

    def flush() -> None:
        piece = "".join(cur).strip()
        cur.clear()
        if piece:
            segs.append(piece)

    while i < n:
        ch = text[i]
        if quote:
            i, quote = _quote_step(text, i, quote, cur)
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
            i += 1
        elif ch == "\\" and i + 1 < n:
            cur.append(text[i:i + 2])
            i += 2
        elif ch == "<" and not text.startswith("<<<", i) and (m := _HEREDOC_RE.match(text, i)):
            pending.append((m.group(3), bool(m.group(1))))
            cur.append(m.group(0))
            i = m.end()
        elif ch == "\n":
            if pending:
                i = _heredoc_end(text, i + 1, pending, cur)
            else:
                i += 1
            flush()
        elif ch == ";" or text.startswith(("&&", "||"), i):
            flush()
            i += 1 if ch == ";" else 2
        elif ch == "&" and text[i - 1:i] not in ("<", ">") and text[i + 1:i + 2] != ">":
            flush()
            i += 1
        else:
            pipes += ch == "|"
            cur.append(ch)
            i += 1
    flush()
    return Command(segs, len(segs) + pipes, text.count("\n") + 1, n)


def last_segment(cmd: Command) -> str:
    """The last non-trivial segment that differs from the first (comments and ``:`` / ``true`` / closers are
    skipped); "" when there is none."""
    first = cmd.segments[0] if cmd.segments else ""
    for seg in reversed(cmd.segments):
        if seg != first and not seg.startswith("#") and seg not in _TRIVIAL:
            return seg
    return ""
