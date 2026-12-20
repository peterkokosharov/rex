# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5
# Licensed under MIT License

"""Mutable state of one ai-rex process (moved out of ``runtime/__main__.py``, cleanup plan step 10).

The REPL agent loop, the permission asker, the newest context status and the cached model list live here, in
one place, so the REPL commands, the helpers and ``main()`` share them. Older callers and tests read and set
them as attributes of ``runtime.__main__`` (``runtime.__main__._REPL_LOOP = loop``); :func:`forward_from` makes
that module pass those names through to this one.
"""

from __future__ import annotations

import sys
import types
from typing import Any

_REPL_LOOP: Any = None  # the agent loop of the REPL / prompt run, created by the first /chat
_ASKER: Any = None  # set by run_interactive / one_shot_asker; None = deny
_LAST_CONTEXT: dict[str, Any] = {}
_DEFAULT_WINDOW_HINTED: set[str] = set()
_CONTEXT_WHERE: dict[str, str] = {}
_MODEL_CACHE: list[str] = []

NAMES = frozenset({"_REPL_LOOP", "_ASKER", "_LAST_CONTEXT", "_DEFAULT_WINDOW_HINTED", "_CONTEXT_WHERE",
                   "_MODEL_CACHE"})
_THIS = sys.modules[__name__]


def _forwarded(name: str) -> property:
    """A data descriptor that reads, writes and deletes ``name`` of this module (pytest's monkeypatch and
    ``from runtime.__main__ import _MODEL_CACHE`` see it like a plain module attribute)."""
    return property(lambda self: getattr(_THIS, name), lambda self, value: setattr(_THIS, name, value),
                    lambda self: delattr(_THIS, name))


class _ForwardingModule(types.ModuleType):
    """A module whose state names (:data:`NAMES`) are those of this module."""


for _name in NAMES:
    setattr(_ForwardingModule, _name, _forwarded(_name))


def forward_from(module_name: str) -> None:
    """Make the module ``module_name`` read and write the state names here (``runtime.__main__`` calls it)."""
    sys.modules[module_name].__class__ = _ForwardingModule
