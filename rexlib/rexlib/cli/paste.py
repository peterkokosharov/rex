# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Unstable (0.x): ``paste_input``, an ``input_fn`` that takes a multi-line paste as ONE prompt.

``input()`` returns at every newline, so pasting 20 lines used to start 20 turns. Two ways to see that the lines
belong together:

1. Bracketed paste: the terminal wraps a paste in ESC[200~ ... ESC[201~ once the app has asked for it (DECSET 2004).
   Windows Terminal, the IntelliJ terminal (JediTerm), xterm, iTerm2, GNOME Terminal and tmux do this. Lines are read
   until the end marker; the markers are removed.
2. Timing: a terminal that sends no markers still delivers the pasted lines at once. After a line, when more input
   is already waiting (``ready``, a few milliseconds), the next line is read too and joined with a newline. A person
   typing the next line needs far longer than the settle time.

A multi-line paste is shown collapsed, ``[Pasted text +N lines]``, and sent whole (the typed echo is erased).

Only for a real terminal: a piped stdin (tests, transcripts) is read one line at a time, as before.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from collections.abc import Callable
from typing import TextIO

START = "\x1b[200~"
END = "\x1b[201~"
ENABLE = "\x1b[?2004h"
DISABLE = "\x1b[?2004l"
GRAY = "\x1b[90m"
RESET = "\x1b[0m"
SETTLE = 0.04  # seconds; pasted lines are already waiting, a typed next line is not
MAX_LINES = 5000  # a runaway source cannot keep the prompt reading forever


def stdin_is_tty() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def stdin_ready(wait: float) -> bool:
    """True when another line of input is waiting, or arrives within ``wait`` seconds."""
    if sys.platform == "win32":
        import msvcrt
        end = time.monotonic() + wait
        while True:
            if msvcrt.kbhit():
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.005)
    import select
    try:
        return bool(select.select([sys.stdin], [], [], wait)[0])
    except (OSError, ValueError):
        return False


def _block(first: str, read: Callable[[str], str]) -> str:
    """``first`` holds START: read until END; markers dropped."""
    parts, line = [], first
    for _ in range(MAX_LINES):
        parts.append(line)
        if END in line:
            break
        try:
            line = read("")
        except EOFError:
            break
    return "\n".join(parts).replace(START, "").replace(END, "")


def _burst(first: str, read: Callable[[str], str], ready: Callable[[float], bool]) -> str:
    lines = [first]
    while len(lines) < MAX_LINES and ready(SETTLE):
        try:
            lines.append(read(""))
        except EOFError:
            break
    return "\n".join(lines)


def _collapse(prompt: str, text: str, out: TextIO) -> None:
    """Replace the echo of a multi-line paste by ``prompt[Pasted text +N lines]`` (like Claude Code): move up over
    the rows the terminal drew for the typed prompt and the pasted lines, clear to the end, print the short form."""
    lines = text.split("\n")
    width = max(shutil.get_terminal_size((80, 24)).columns, 20)
    rows = sum(max(1, -(-(len(line) + (len(prompt) if i == 0 else 0)) // width)) for i, line in enumerate(lines))
    out.write(f"\x1b[{rows}A\r\x1b[J{prompt}{GRAY}[Pasted text +{len(lines)} lines]{RESET}\n")
    out.flush()


def paste_input(prompt: str, *, read: Callable[[str], str] = input, ready: Callable[[float], bool] = stdin_ready,
                tty: Callable[[], bool] = stdin_is_tty, out: TextIO | None = None,
                vt: bool = os.name != "nt") -> str:
    """Show ``prompt`` and return what was typed or pasted as one string (lines joined with newlines).

    A multi-line paste is shown collapsed as ``[Pasted text +N lines]`` and returned whole. ``vt``: the terminal
    understands escape sequences (bracketed paste, cursor movement); the app decides (a legacy Windows console does
    not). ``EOFError`` and ``KeyboardInterrupt`` pass through from ``read``. The other keywords are for tests."""
    if not tty():
        return read(prompt)
    out = out if out is not None else sys.stdout
    if vt:
        out.write(ENABLE)
        out.flush()
    try:
        first = read(prompt)
    finally:
        if vt:
            out.write(DISABLE)
            out.flush()
    text = _block(first, read) if START in first else _burst(first.replace(END, ""), read, ready)
    if vt and "\n" in text:
        _collapse(prompt, text, out)
    return text
