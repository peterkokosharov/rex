# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): the line console of ``rexlib.cli``: output with optional colours, input through a function."""

from __future__ import annotations

from collections.abc import Callable
from typing import TextIO

RESET = "\033[0m"
GRAY = "\033[90m"
RED = "\033[31m"
CYAN = "\033[36m"
YELLOW = "\033[33m"


class Console:
    """Writes to ``output`` (flushed per write) and reads with ``input_fn``. ``colour`` adds ANSI colours (only
    for an interactive terminal); ``echo`` writes each line read after the prompt (a piped transcript then reads
    like a session). Knows whether the cursor is at the start of a line, so notes never land inside an answer."""

    def __init__(self, output: TextIO, input_fn: Callable[[str], str], *, colour: bool, echo: bool) -> None:
        self.output, self.input_fn, self.colour, self.echo = output, input_fn, colour, echo
        self.at_line_start = True

    def write(self, text: str) -> None:
        if not text:
            return
        self.output.write(text)
        self.output.flush()
        self.at_line_start = text.endswith("\n")

    def end_line(self) -> None:
        """Start a new line unless the cursor is already at the start of one."""
        if not self.at_line_start:
            self.write("\n")

    def paint(self, text: str, colour: str) -> str:
        return f"{colour}{text}{RESET}" if self.colour and colour and text else text

    def line(self, text: str = "", colour: str = "") -> None:
        """One line of its own (a new line first when an answer is still open)."""
        self.end_line()
        self.write(self.paint(text, colour) + "\n")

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
