# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Deprecated alias: the orchestrator moved to ``ai_runtime_rex.extras.orchestrator`` (cleanup plan step 12).

``orchestrator`` and every ``orchestrator.<sub>`` resolve to the identical module objects of the new package, so
old imports, ``isinstance`` checks and monkeypatch targets keep working. Warns once; removed in the next release.
"""
from __future__ import annotations

import importlib
import sys

from ai_runtime_rex import _shim

_NEW = "ai_runtime_rex.extras.orchestrator"

_shim.deprecated(__name__, _NEW)
_shim.install({__name__: _NEW}, warn_all=False)
sys.modules[__name__] = importlib.import_module(_NEW)
