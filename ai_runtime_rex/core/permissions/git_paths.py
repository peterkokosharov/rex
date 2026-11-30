# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Write/edit tools never touch git's own control files (defence in depth next to the Docker read-only mounts).

``.git`` (file or folder, at any depth, and everything below it), ``.gitmodules`` and the ``core.hooksPath`` folder
of the repo config (plus ``.husky`` itself when that path ends in ``/_``) hold code the HOST runs at the next git
command. Denied in every mode, whatever the rules say."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_PATH_KEYS = ("path", "dest", "destination", "to", "target", "new_path")
MESSAGE = ("Permission denied (git control files are protected: .git, .gitmodules and the git hooks folder "
           "are changed on the host, not by a tool)")


def _hooks_dirs(workspace: str) -> list[str]:
    """Normalised absolute folders the repo's ``core.hooksPath`` makes executable (inside the workspace only)."""
    from ..guard.gitprotect import _config_hooks_path  # lazy: the guard package is heavy
    value = _config_hooks_path(Path(workspace) / ".git" / "config")
    if not value:
        return []
    target = Path(value) if os.path.isabs(value) else Path(workspace) / value
    dirs = [target]
    if target.name == "_":  # husky v9: the stubs run ``.husky/<hook>``
        dirs.append(target.parent)
    return [os.path.normcase(os.path.realpath(d)) for d in dirs]


def _forbidden(abs_path: str, workspace: str, hooks: list[str]) -> bool:
    low = os.path.normcase(abs_path)
    base = os.path.normcase(workspace).rstrip(os.sep) + os.sep
    parts = Path(low[len(base):] if low.startswith(base) else low).parts  # a ``.git`` ABOVE the workspace is not ours
    if not parts:
        return False
    if ".git" in parts or parts[-1:] == (".gitmodules",):
        return True
    return any(low == h or low.startswith(h.rstrip(os.sep) + os.sep) for h in hooks)


def protected_git_path(tool: str, args: dict[str, Any], workspace: str) -> bool:
    """True when a fileops/edit WRITE call names a git control file (written path or its symlink target)."""
    if tool not in ("fileops", "edit"):
        return False
    ws = os.path.realpath(workspace or ".")
    hooks = _hooks_dirs(ws)
    for key in _PATH_KEYS:
        raw = args.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        joined = raw if os.path.isabs(raw) else os.path.join(ws, raw)
        for cand in (os.path.normpath(joined), os.path.realpath(joined)):
            if _forbidden(cand, ws, hooks):
                return True
    return False
