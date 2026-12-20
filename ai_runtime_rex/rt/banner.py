# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The rex start banner (the same 2-line banner as ``rex rt``): its text and ASCII fallback, and ``start_banner`` for
the commands that print it (``rex help``, ``rex doctor``, ``rex sysinfo``). It lives with the other rex parts of the
prompt, below the CLI app (``runtime``) and not in ``cli/``; the CLI app imports it from here."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from ai_runtime_rex.core.cli import ansi

_LOGO = "▟▛"  # the two-glyph T-rex head of the banner
_DOT = "·"


def startup_banner(version: str, model: Any, backend: Any, workspace: Any, ascii_only: bool = False) -> str:
    """The 2-line REPL start banner (owner's pick: the compact form in docs/design/2026-11-28-banner-variants.md)."""
    logo, dot = (">>", ".") if ascii_only else (_LOGO, _DOT)
    return (f"{ansi.cyan(logo)} {ansi.bold('rex ' + version)} {dot} {model} via {backend}\n"
            f"   {ansi.gray(str(workspace))} {dot} {ansi.cyan('/help')}")


def needs_ascii(stream: Any) -> bool:
    """True when ``stream`` cannot print the banner glyphs (its encoding) or the terminal is ``TERM=dumb``."""
    if os.environ.get("TERM") == "dumb":
        return True
    try:
        (_LOGO + _DOT).encode(getattr(stream, "encoding", None) or "ascii")
    except (LookupError, UnicodeEncodeError):
        return True
    return False


def start_banner(version: str, model: str, backend: str, workspace: Path | None = None) -> str:
    return startup_banner(version, model, backend, workspace or Path.cwd(), ascii_only=needs_ascii(sys.stdout))
