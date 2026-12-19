# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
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

__version__ = "0.4.0"

from . import _shim  # noqa: E402

_shim.install(_shim.MOVED_MODULES)
