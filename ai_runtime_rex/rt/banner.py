# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The rex start banner (the same 2-line banner as ``rex rt``), for the commands that print it (``rex help``,
``rex doctor``, ``rex sysinfo``). It lives with the other rex parts of the prompt, not in ``cli/``: the banner text
comes from the engine's ``runtime.repl_helpers``."""

from __future__ import annotations

import sys
from pathlib import Path


def start_banner(version: str, model: str, backend: str, workspace: Path | None = None) -> str:
    from runtime.repl_helpers import needs_ascii, startup_banner
    return startup_banner(version, model, backend, workspace or Path.cwd(), ascii_only=needs_ascii(sys.stdout))
