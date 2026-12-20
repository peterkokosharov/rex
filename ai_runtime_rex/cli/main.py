# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Entry point ``rex cli``: check the terminal, put the vendored toolkit first, open the application. Only the
command line is read here (``--model``, ``--base-url``, ``--workspace``, ``--local-tools``)."""

from __future__ import annotations

import argparse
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


def parse_args(argv: list[str]) -> argparse.Namespace:
    """The ``rex cli`` options; empty = not given (the engine's own settings decide)."""
    parser = argparse.ArgumentParser(prog="rex cli", description="the rex terminal UI (a chat with the ai-rex engine)")
    parser.add_argument("-m", "--model", default="", help="model name (default: rex.config / AI_REX_MODEL / sonnet)")
    parser.add_argument("--base-url", default="", help="backend URL (default: rex.config / AI_REX_BASE_URL / :4000)")
    parser.add_argument("--workspace", "--cwd", default="", dest="workspace", help="folder the agent works in")
    parser.add_argument("--local-tools", action="store_true",
                        help="DEV ONLY: run the agent's tools on this machine instead of in the Docker guard")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    """Run ``rex cli``; returns the exit code."""
    args = parse_args(list(argv or []))
    if not has_terminal():
        print(NO_TERMINAL, file=sys.stderr)
        return EXIT_NO_TERMINAL
    if not use_vendored_toolkit():
        print(NO_TOOLKIT.format(name=paths.TOOLKIT, where=paths.toolkit_dir()), file=sys.stderr)
        return EXIT_NO_TOOLKIT
    from .app import run_app
    from ai_runtime_rex.appkit.engine_child import ChatOptions
    return run_app(ChatOptions(args.model, args.base_url, args.workspace, args.local_tools))


if __name__ == "__main__":
    raise SystemExit(main())
