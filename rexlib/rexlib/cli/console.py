# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): the line console of ``rexlib.cli``: output with optional colours, input through a function.

Every text that reaches the terminal through ``write``, ``line``, ``note``, ``error`` or the echo passes ``clean``
first: model tokens, tool summaries and details, server error texts and notices come from outside, and a control
sequence in them could erase lines, move the cursor, retitle the window or write the clipboard (OSC 52). Only the
console's own colour codes are written raw.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TextIO

RESET = "\033[0m"
GRAY = "\033[90m"
RED = "\033[31m"
CYAN = "\033[36m"
YELLOW = "\033[33m"

# C0 controls except TAB and LF, DEL, ESC (in C0), C1 controls (U+0080-U+009F, e.g. the 8-bit CSI U+009B), and the
# bidi embedding, override and isolate controls (U+202A-U+202E, U+2066-U+2069) that reorder what is shown
_CONTROLS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")


def clean(text: str) -> str:
    """``text`` without control characters and bidi controls (TAB and LF kept); each one becomes nothing, so an
    escape sequence loses its ESC and is left as plain, harmless characters. Permission texts are first made
    visible (``rexlib.cli.render.visible``), so there a bidi control shows as ``<U+202E>`` instead."""
    return _CONTROLS.sub("", text)


class Console:
    """Writes to ``output`` (flushed per write) and reads with ``input_fn``. ``colour`` adds ANSI colours (only
    for an interactive terminal); ``echo`` writes each line read after the prompt (a piped transcript then reads
    like a session). Knows whether the cursor is at the start of a line, so notes never land inside an answer."""

    def __init__(self, output: TextIO, input_fn: Callable[[str], str], *, colour: bool, echo: bool) -> None:
        self.output, self.input_fn, self.colour, self.echo = output, input_fn, colour, echo
        self.at_line_start = True

    def _raw(self, text: str) -> None:
        if not text:
            return
        self.output.write(text)
        self.output.flush()
        self.at_line_start = text.endswith("\n")

    def write(self, text: str) -> None:
        """Outside text (a streamed token, an answer) as it is, control characters removed."""
        self._raw(clean(text))

    def end_line(self) -> None:
        """Start a new line unless the cursor is already at the start of one."""
        if not self.at_line_start:
            self._raw("\n")

    def paint(self, text: str, colour: str) -> str:
        return f"{colour}{text}{RESET}" if self.colour and colour and text else text

    def line(self, text: str = "", colour: str = "") -> None:
        """One line of its own (a new line first when an answer is still open); ``text`` is cleaned."""
        self.end_line()
        self._raw(self.paint(clean(text), colour) + "\n")

    def note(self, text: str) -> None:
        self.line(text, GRAY)

    def error(self, text: str) -> None:
        self.line(text, RED)

    def read(self, prompt: str) -> str:
        """One line from ``input_fn`` (``EOFError`` and ``KeyboardInterrupt`` pass through)."""
        self.end_line()
        text = self.input_fn(prompt)
        if self.echo:
            self.write(text + "\n")
        self.at_line_start = True
        return text
