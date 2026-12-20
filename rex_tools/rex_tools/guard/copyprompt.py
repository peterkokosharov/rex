# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The terminal question of the guard copy mode: a changed file that a host action would run (hook manager,
git attributes, build files) or a very large change is shown with its diff and needs an explicit yes.

Anything but ``y`` or ``a`` (empty line, EOF, Ctrl+C) is a no. ``a`` answers yes to the rest of this sync.
"""

from __future__ import annotations

import sys
from typing import Callable


def _isatty(stream: object) -> bool:
    try:
        return bool(stream.isatty())  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        return False


_INVISIBLE = frozenset(chr(c) for c in (0x200b, 0x200c, 0x200d, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e,
                                       0x2028, 0x2029, 0x2066, 0x2067, 0x2068, 0x2069, 0xfeff, 0x061c, 0x180e))


def _printable(text: object) -> str:
    """``text`` with control characters (except newline and tab) shown as escapes: it comes from the container."""
    out = []
    for c in str(text):
        code = ord(c)
        keep = c in ("\n", "\t") or (code >= 32 and not 0x7F <= code <= 0x9F and c not in _INVISIBLE)
        out.append(c if keep else f"\\u{code:04x}")
    return "".join(out)


Approver = Callable[[str, str, str], bool]


def terminal_approver() -> Approver | None:
    """An approver that asks on stderr / stdin, or None when they are not a terminal (nothing then lands)."""
    if not (_isatty(sys.stdin) and _isatty(sys.stderr)):
        return None
    state = {"all": False}

    def approve(kind: str, title: str, detail: str) -> bool:
        if state["all"] and kind != "bulk":
            return True
        sys.stderr.write(f"\nCopy sync needs your decision ({kind}): {_printable(title)}\n")
        if detail:
            sys.stderr.write(_printable(detail) + "\n")
        sys.stderr.write("Apply to the host? [y]es / [a]ll the rest of this sync / [N]o: ")
        sys.stderr.flush()
        try:
            answer = sys.stdin.readline().strip().lower()
        except (EOFError, KeyboardInterrupt, OSError):
            return False
        if answer == "a":
            state["all"] = True
        return answer in ("y", "a")

    approve.begin = lambda: state.update({"all": False})  # type: ignore[attr-defined]
    return approve
