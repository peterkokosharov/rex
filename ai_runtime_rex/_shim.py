# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License
"""Back-compat aliases for moved modules and names (cleanup plan step 12; removed one release later).

An old import path resolves to the *identical* object at its new home, so ``isinstance`` checks and
``monkeypatch`` targets keep working. Each old module path warns once (``DeprecationWarning``) when it is first
imported; our own code imports the new paths only. The table of moves lives here, at the namespace root, so the
engine (``ai_runtime_rex.core``) never names ``ai_runtime_rex.extras`` itself.
"""

from __future__ import annotations

import importlib.abc
import importlib.util
import sys
import warnings
from typing import Any

_PERMISSIONS = "ai_runtime_rex.core.permissions"
_EXECUTOR = "ai_runtime_rex.extras.permissions.executor"

# Old module path -> new module path. A prefix entry also maps every sub-module below it.
MOVED_MODULES: dict[str, str] = {
    "ai_runtime_rex.core.rex": "ai_runtime_rex.extras.rex",
    "ai_runtime_rex.core.permissions.policy": "ai_runtime_rex.extras.permissions.policy",
    "ai_runtime_rex.core.permissions.executor": _EXECUTOR,
    "ai_runtime_rex.core.tools.taskspawn": "ai_runtime_rex.extras.orchestrator.taskspawn",  # step 13
    "ai_runtime_rex.core.guard.sandbox": "ai_runtime_rex.extras.sandbox",  # step 6b (single user: not a library part)
}

# The library parts (step 6): old module path -> its place in ``rex_tools``. The same module object, no warning (the
# engine still serves these paths: ``core.tools`` and ``core.permissions`` stay as shim packages). A prefix entry
# also maps every sub-module below it. ``MOVED_MODULES`` is installed after this table and so wins
# (``core.guard.sandbox`` is in ``extras``, not in the library).
_LIB = "ai_runtime_rex.core."
LIBRARY_MODULES: dict[str, str] = {
    **{_LIB + a: "rex_tools." + a for a in ("guard", "native", "security")},
    _LIB + "tools.engines": "rex_tools.engines",
    **{_LIB + "tools." + n: "rex_tools." + n for n in (
        "bash", "bash_util", "diagram", "edit", "fileops", "git", "regex_guard", "webfetch", "websearch", "winjob")},
    **{_LIB + "permissions." + n: "rex_tools.permissions." + n for n in (
        "actions", "allow_buffer", "base", "bash_allow", "bash_parse", "bash_words", "git_opts", "git_paths",
        "git_subject", "globs", "memory_buffer", "own_paths", "path_norm", "real_paths", "rules", "secret_paths",
        "skip", "store", "vcs_remote")},
}

# (old package, name) -> new module that defines the name: re-exports that a package served before the move.
MOVED_NAMES: dict[tuple[str, str], str] = {
    **{("ai_runtime_rex.core", n): "ai_runtime_rex.extras.rex"
       for n in ("REX", "AgentRole", "AgentContext", "AgentResult", "SubagentHandle", "Subscription")},
    (_PERMISSIONS, "DefaultPermissionPolicy"): "ai_runtime_rex.extras.permissions.policy",
    (_PERMISSIONS, "PermissionCheckingExecutor"): _EXECUTOR,
    (_PERMISSIONS, "create_permission_executor"): _EXECUTOR,
    (_LIB + "guard", "SandboxManager"): "ai_runtime_rex.extras.sandbox",  # step 6b; served by the alias loader
    # step 13: the task tool is orchestration (one implementation, in the orchestrator)
    **{(pkg, n): "ai_runtime_rex.extras.orchestrator.taskspawn"
       for pkg in ("ai_runtime_rex.core", "ai_runtime_rex.core.tools")
       for n in ("TaskSpawnTool", "create_taskspawn_tool")},
}


def deprecated(old: str, new: str, stacklevel: int = 3) -> None:
    """Warn that the import path ``old`` is deprecated in favour of ``new``.

    The default ``stacklevel`` points at the importer when called from a shim module's body or from an import
    loader (the frames of the import machinery are skipped by ``warnings``).
    """
    warnings.warn(f"{old} is deprecated; import {new} instead (the old path goes away in the next release)",
                  DeprecationWarning, stacklevel=stacklevel)


class _AliasLoader(importlib.abc.Loader):
    """Load an old module path by returning the real module object of its new path."""

    def __init__(self, old: str, target: str, warn: bool) -> None:
        self._old, self._target, self._warn = old, target, warn
        self._real_spec: Any = None

    def create_module(self, spec: Any) -> Any:
        if self._warn:
            deprecated(self._old, self._target)
        module = importlib.import_module(self._target)
        self._real_spec = module.__spec__
        vars(module).update({"__getattr__": lambda n: moved_name(self._old, n)} if self._old == _LIB + "guard" else {})
        return module

    def exec_module(self, module: Any) -> None:
        # importlib has just stamped the alias spec on the real module; put its own spec back so
        # `__package__ == __spec__.parent` holds (the alias lives only as a key in sys.modules).
        if self._real_spec is not None:
            module.__spec__ = self._real_spec


class AliasFinder(importlib.abc.MetaPathFinder):
    """Map ``old`` and every ``old.<sub>`` to ``new`` / ``new.<sub>`` (same objects).

    ``warn_all`` warns for sub-modules too; otherwise only the exact entries of a table warn (a package shim
    such as a package-level shim warns once in its own ``__init__``).
    """

    def __init__(self, table: dict[str, str], warn_all: bool = True, warn: bool = True) -> None:
        self.table, self.warn_all, self.warn = dict(table), warn_all, warn

    def find_spec(self, name: str, path: Any = None, target: Any = None) -> Any:
        for old, new in self.table.items():
            if name == old or name.startswith(old + "."):
                return importlib.util.spec_from_loader(
                    name, _AliasLoader(name, new + name[len(old):], self.warn and (self.warn_all or name == old)))
        return None


def install(table: dict[str, str], warn_all: bool = True, warn: bool = True) -> None:
    """Put one alias finder for ``table`` first on ``sys.meta_path`` (idempotent per table); ``warn=False``: silent."""
    if not any(isinstance(f, AliasFinder) and f.table == table for f in sys.meta_path):
        sys.meta_path.insert(0, AliasFinder(table, warn_all, warn))


def moved_name(package: str, name: str) -> Any:
    """Module ``__getattr__`` helper: resolve a name that ``package`` re-exported before the move.

    Warns once per name (the value is then cached on the package); raises AttributeError for unknown names.
    """
    target = MOVED_NAMES.get((package, name))
    if target is None and f"{package}.{name}" in MOVED_MODULES:  # ``from old.package import moved_module``
        return importlib.import_module(f"{package}.{name}")
    if target is None:
        raise AttributeError(f"module {package!r} has no attribute {name!r}")
    deprecated(f"{package}.{name}", f"{target}.{name}", stacklevel=4)
    value = getattr(importlib.import_module(target), name)
    setattr(sys.modules[package], name, value)
    return value
