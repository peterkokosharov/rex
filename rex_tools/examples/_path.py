# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Imported first by every example: in a checkout (nothing pip-installed) put rex_tools and rexlib on sys.path."""

import sys
from pathlib import Path

try:
    import rex_tools  # noqa: F401  (installed: nothing to do)
except ImportError:
    _here = Path(__file__).resolve().parent
    sys.path[:0] = [str(_here.parent), str(_here.parent.parent / "rexlib")]  # <repo>/rex_tools and <repo>/rexlib
