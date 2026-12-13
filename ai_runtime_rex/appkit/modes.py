# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The modes of ``rex``, their honest status and the short names: the ONE source (UI-neutral, stdlib only).

``ai_runtime_rex.cli.launch`` re-exports these names (``launch.STATUS`` is this ``STATUS``); help, the man page,
README.md, docs/WINDOWS.md, ``rex doctor`` and the menus of every front-end are built from them, and tests keep
the texts equal.
"""

from __future__ import annotations

NOT_IMPLEMENTED = "not implemented yet"  # one text for every planned mode that is not built
PLANNED = {"wizard": "allow/deny rex tools and install plug-ins via the plug-in host",
           "ui": "the desktop window",
           "web": "the browser UI; being built on branch feat/web, not in this install",
           "llmproxy": "OpenAI-compatible proxy on --port using rex's models",
           "mcp-server": "serves rex's tools over MCP, stdio or --port"}
#: Short names: ``rex auto`` is ``rex autodiscovery``. Both words run the same code.
ALIASES = {"auto": "autodiscovery"}
# The honest status of every mode, one text each: rex help, the man page, README.md and docs/WINDOWS.md repeat it
# (tests/test_help_docs.py keeps them equal to this table).
STATUS = {"rt": "works",
          "cli": "works: chat; menus partly not implemented yet",
          "autodiscovery": "works: P0 tools (--all adds P1); saves to the inventory",
          "wizard": NOT_IMPLEMENTED, "ui": NOT_IMPLEMENTED,
          "web": NOT_IMPLEMENTED + " in this release; being built on branch feat/web",
          "llmproxy": NOT_IMPLEMENTED, "mcp-server": NOT_IMPLEMENTED, "doctor": "works",
          "sysinfo": "works: quick check, updates the inventory",
          "help": "works"}


def canonical(word: str) -> str:
    """The mode name for WORD: an alias becomes its mode, anything else is returned unchanged."""
    return ALIASES.get(word, word)


def label(mode: str) -> str:
    """How a mode is written in help and menus: ``auto (autodiscovery)`` for a mode with a short name."""
    short = next((a for a, m in ALIASES.items() if m == mode), None)
    return f"{short} ({mode})" if short else mode


def not_implemented_text(mode: str) -> str:
    """``"<mode>: not implemented yet (planned: ...)"`` for a planned mode (the text of ``rex MODE``)."""
    planned = PLANNED.get(mode)
    return f"{mode}: {NOT_IMPLEMENTED}" + (f" (planned: {planned})" if planned else "")
