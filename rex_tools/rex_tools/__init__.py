# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""rex_tools: permission rules, command guard and the file, shell, git and web tools of rex.

Standard library plus ``rexlib``. The host seam is ``rex_tools.host`` (``configure``). The names below load on first
use (so ``import rex_tools`` stays light and does not depend on the order of the host's wiring); ``Verdict`` and
``Guard`` are short names for ``RuleVerdict`` and ``GuardClient``.
"""

import importlib

from .version import __version__

_LAZY = {
    ".permissions": "PermissionRules RuleVerdict Verdict=RuleVerdict RuleParseError parse_rule PermissionResult "
                    "PermissionDeniedError PermissionAskError",
    ".guard": "GuardClient Guard=GuardClient get_guard_client",
    ".bash": "BashTool create_bash_tool", ".diagram": "DiagramTool create_diagram_tool",
    ".edit": "EditTool create_edit_tool", ".fileops": "FileOpsTool create_fileops_tool",
    ".git": "GitTool create_git_tool", ".webfetch": "WebFetchTool create_webfetch_tool",
    ".websearch": "WebSearchTool create_websearch_tool",
}
# public name -> (module, real name); "Alias=Real" in the table above
_WHERE = {item.split("=")[0]: (module, item.split("=")[-1]) for module, names in _LAZY.items()
          for item in names.split()} | {n: (f".{n}", "") for n in ("host", "native")}
__all__ = ["__version__", *_WHERE]


def __getattr__(name: str) -> object:
    if name not in _WHERE:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module, real = _WHERE[name]
    try:  # an AttributeError raised inside the submodule must not look like a missing name of this package
        m = importlib.import_module(module, __name__)
        return getattr(m, real) if real else m
    except AttributeError as exc:
        raise ImportError(f"cannot load {name!r}: importing {module[1:]} failed with {exc!r}") from exc
