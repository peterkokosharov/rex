# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Write/edit tools never touch git's own control files (defence in depth next to the Docker read-only mounts).

``.git`` (file or folder, at any depth, and everything below it) is denied in every mode. In guard mode
(``guarded=True``) ``.gitmodules`` , ``.gitattributes`` (filter and diff drivers) and the ``core.hooksPath`` folder of the repo config (plus ``.husky`` itself when
that path ends in ``/_``) are denied too: the HOST runs that code at the next git command. In local mode those are
ordinary project files (a false refusal otherwise). Names are compared case-folded on every platform (macOS is
case-insensitive), so ``.Git`` counts as ``.git``."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_SECTION = re.compile(r'\[\s*([^\s\]"]+)')
_HOOKS_PATH = re.compile(r"hookspath\s*=\s*(.*)$", re.IGNORECASE)
_PATH_KEYS = ("path", "dest", "destination", "to", "target", "new_path")
MESSAGE = ("Permission denied (git control files are protected: .git, .gitmodules, .gitattributes and the git hooks folder "
           "cannot be written by a tool; change them by hand in your own shell on the host)")


def _config_hooks_path(config: Path) -> str | None:
    """The value of ``core.hooksPath`` in the git config file ``config`` (includes are not followed), or None."""
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    section, found = "", None
    for line in text.splitlines():
        line = line.strip()
        m = _SECTION.match(line)
        if m:
            section = m.group(1).lower()
            continue
        m = _HOOKS_PATH.match(line)
        if m and section == "core":
            found = m.group(1).split(" #")[0].strip().strip('"') or None
    return found


def _fold(path: str) -> str:
    return os.path.normcase(path).casefold()


def _hooks_dirs(workspace: str) -> list[str]:
    """Case-folded absolute folders the repo's ``core.hooksPath`` makes executable."""
    value = _config_hooks_path(Path(workspace) / ".git" / "config")
    if not value:
        return []
    target = Path(value) if os.path.isabs(value) else Path(workspace) / value
    dirs = [target]
    if target.name == "_":  # husky v9: the stubs run ``.husky/<hook>``
        dirs.append(target.parent)
    return [_fold(os.path.realpath(d)) for d in dirs]


def _forbidden(abs_path: str, workspace: str, hooks: list[str], guarded: bool) -> bool:
    low = _fold(abs_path)
    base = _fold(workspace).rstrip(os.sep) + os.sep
    rel = Path(low[len(base):] if low.startswith(base) else low).parts  # a ``.git`` ABOVE the workspace is not ours
    parts = tuple(q for p in rel for q in p.split("\\") if q)  # a backslash separates on every OS (it is a name char on POSIX)
    if not parts:
        return False
    if ".git" in parts:
        return True
    if not guarded:
        return False
    if parts[-1:] in ((".gitmodules",), (".gitattributes",)):
        return True
    return any(low == h or low.startswith(h.rstrip(os.sep) + os.sep) for h in hooks)


def protected_git_path(tool: str, args: dict[str, Any], workspace: str, guarded: bool = True) -> bool:
    """True when a fileops/edit WRITE call names a git control file (written path or its symlink target);
    ``.gitmodules`` and the hooks folder only when ``guarded`` (guard mode)."""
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
            if _forbidden(cand, ws, hooks, guarded):
                return True
    return False
