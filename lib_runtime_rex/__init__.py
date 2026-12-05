# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""lib_runtime_rex: the rex agent runtime as a library (lib-rex; plan: docs/design/2026-12-04-lib-rex.md).

Five lines give a working app::

    from lib_runtime_rex import Config, Runtime

    cfg = Config(model="nemotron-ultra", port=4000, db="~/.rex/hans.db", profile="hans")
    with Runtime(cfg) as rex:
        print(rex.ask("Which button closes a ticket?"))

or a blocking prompt in the terminal: ``run(model="nemotron-ultra", port=4000, profile="hans")``.

Public = ``__all__`` below; everything under ``ai_runtime_rex`` is internal. ``__version__`` is re-exported from
``ai_runtime_rex.__version__``, the one version source.
"""

from __future__ import annotations

from ai_runtime_rex import __version__
from ai_runtime_rex.api import Agent, AgentEvent

from .config import Config, ConfigError
from .profile import Profile, load_profile
from .runtime import Runtime, run



def _warn_if_both_distributions() -> None:
    """ai-rex and lib-runtime-rex both ship ``ai_runtime_rex``: installed together, the files overwrite each other."""
    try:
        from importlib import metadata

        found = [name for name in ("ai-rex", "lib-runtime-rex") if metadata.distribution(name) is not None]
    except Exception:  # metadata.PackageNotFoundError for the missing one, or any odd install: stay silent
        return
    if len(found) == 2:
        import warnings

        warnings.warn("ai-rex and lib-runtime-rex are both installed here; both ship ai_runtime_rex. "
                      "Use one of them per environment.", RuntimeWarning, stacklevel=2)

__all__ = ["Agent", "AgentEvent", "Config", "ConfigError", "Profile", "Runtime", "__version__", "load_profile",
           "run"]


_warn_if_both_distributions()
