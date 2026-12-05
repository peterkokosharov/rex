# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Entry point ``rex``: check the terminal, put the vendored toolkit first, open the application. No logic here."""

from __future__ import annotations

import importlib.util
import sys
from typing import Optional, TextIO

from . import paths

NO_TERMINAL = "rex needs a terminal; use ai-rex for pipes and scripts"
NO_TOOLKIT = "rex: the text UI toolkit ({name}) is missing: expected in {where}"
EXIT_NO_TERMINAL = 2
EXIT_NO_TOOLKIT = 3


def has_terminal(stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> bool:
    """True when both stdin and stdout are terminals."""
    streams = (stdin or sys.stdin, stdout or sys.stdout)
    return all(s is not None and hasattr(s, "isatty") and s.isatty() for s in streams)


def use_vendored_toolkit() -> bool:
    """Put ``vendor/`` first on ``sys.path`` (plan D6: an installed copy must not shadow the pinned one); True when
    the toolkit can be imported from there or anywhere else."""
    vendor = str(paths.vendor_dir())
    if paths.toolkit_dir().is_dir():
        if vendor in sys.path:
            sys.path.remove(vendor)
        sys.path.insert(0, vendor)
    return importlib.util.find_spec(paths.TOOLKIT) is not None


def main(argv: Optional[list[str]] = None) -> int:
    """Run ``rex``; returns the exit code."""
    if not has_terminal():
        print(NO_TERMINAL, file=sys.stderr)
        return EXIT_NO_TERMINAL
    if not use_vendored_toolkit():
        print(NO_TOOLKIT.format(name=paths.TOOLKIT, where=paths.toolkit_dir()), file=sys.stderr)
        return EXIT_NO_TOOLKIT
    from .app import run_app
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
