# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia-nemotron-super, claude-opus-5-5
# Licensed under MIT License
"""Deprecated alias: the engine moved to ``ai_runtime_rex.core``.

``runtimelib`` and every ``runtimelib.<sub>`` resolve to the identical module object as ``ai_runtime_rex.core`` /
``ai_runtime_rex.core.<sub>``, so old import paths and isinstance checks keep working. Warns once on first import
(our own code imports ``ai_runtime_rex.core`` only). Removed at arch step 21.
"""
from __future__ import annotations

import importlib
import sys

from ai_runtime_rex import _shim

_NEW = "ai_runtime_rex.core"

_shim.deprecated(__name__, _NEW)
_shim.install({__name__: _NEW}, warn_all=False)
# Bind this module to the real core package object right now (its __version__ comes from ai_runtime_rex).
sys.modules[__name__] = importlib.import_module(_NEW)
