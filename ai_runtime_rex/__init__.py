# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5, claude-opus-5-6
# Licensed under MIT License
"""ai_runtime_rex: the one Python namespace of rex.

``core`` is the engine (agent loop, llm, tools, permissions, guard, mcp, acp, ...), ``runtime`` the environment and
``rex.config`` resolution plus the embed facade, ``api`` the ``Agent`` facade, and ``extras`` the optional layers
on top of the engine (the sub-agent orchestrator, the legacy ``REX`` facade and the old permission system). The
engine never imports ``extras``. The old top-level packages (``runtimelib``, ``rex_runtime_lib``,
``orchestrator``) are gone (arch step 1b); the old module paths listed in ``_shim`` are deprecated aliases for one release.

``__version__`` below is the single source of the version: ``pyproject.toml`` (dynamic version),
``packaging/app.toml`` (``version_file``) and every shim read it from here.
"""

__version__ = "0.5.4"

import sys as _sys
from pathlib import Path as _Path

# A checkout keeps rexlib as the project folder <root>/rexlib (package rexlib/rexlib): put that folder on sys.path
# so ``import rexlib`` works for every entry point, also those that never import ``core`` (rex web). The wheel,
# deb and zip carry the package top level; nothing is appended there (same rule as in ``core/__init__``).
# rex_mcp (the MCP client library) and rex_tools (the safety layer and tools) are laid out the same way:
# <root>/rex_mcp holds the package rex_mcp/rex_mcp.
for _lib in ("rexlib", "rex_mcp", "rex_tools"):
    _PROJECT = _Path(__file__).resolve().parent.parent / _lib
    if (_PROJECT / _lib / "__init__.py").is_file() and str(_PROJECT) not in _sys.path:
        _sys.path.append(str(_PROJECT))

from . import _shim  # noqa: E402

_shim.install(_shim.LIBRARY_MODULES, warn=False)  # first: MOVED_MODULES below takes precedence
_shim.install(_shim.MOVED_MODULES)
