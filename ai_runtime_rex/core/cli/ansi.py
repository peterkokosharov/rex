# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Small ANSI helpers (stdlib only).

Output is append-only: colour codes (SGR), each closed with RESET, and nothing else. No cursor moves, no
line erase, no carriage-return redraws: they break JetBrains JediTerm and GNOME Terminal when mixed with
streamed text.
"""

from __future__ import annotations

import os
from typing import Any
import shutil
import sys


def supports_color(stream: Any = None) -> bool:
    s = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(s, "isatty") and s.isatty()


COLOR = supports_color()
RESET = "\033[0m"


def _wrap(code: str, text: str) -> str:
    if not COLOR:
        return text
    return f"\033[{code}m{text}{RESET}"


def bold(text: str) -> str:
    return _wrap("1", text)


def dim(text: str) -> str:
    return _wrap("2", text)


def red(text: str) -> str:
    return _wrap("31", text)


def green(text: str) -> str:
    return _wrap("32", text)


def yellow(text: str) -> str:
    return _wrap("33", text)


def blue(text: str) -> str:
    return _wrap("34", text)


def cyan(text: str) -> str:
    return _wrap("36", text)


def gray(text: str) -> str:
    return _wrap("90", text)


def term_width() -> int:
    return shutil.get_terminal_size((80, 24)).columns
