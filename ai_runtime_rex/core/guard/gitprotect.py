# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Keep the host's ``.git`` out of reach of the Docker guard (review 2026-11-30 #4).

Two layers:

1. ``git_protect_mounts``: the WHOLE ``.git`` directory (or, for a gitfile, the gitfile and the directory it
   points to, plus a worktree's common dir) is mounted read-only over the rw workspace mount. Hooks, config,
   submodule hooks (``.git/modules/*``) and a missing ``hooks`` folder are all covered; git writes (add, commit,
   branch) are therefore not done in the container but on the host.
2. ``record_git_identity`` / ``check_git_identity``: a mount point cannot be renamed on Linux (EBUSY), but if there
   was no ``.git`` at session start the container could create one. The host records the identity of ``.git``
   (real path, device/inode, hash of the config and of the hook names) when the guard starts, and refuses to run a
   host git command when it changed.
"""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Any

_ABSENT = "absent"


def _gitdir_of(git: Path) -> list[Path]:
    """Directories a gitfile ``git`` points to: its gitdir and, for a worktree, the common dir."""
    try:
        text = git.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return []
    if not text.startswith("gitdir:"):
        return []
    gitdir = Path(text[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = git.parent / gitdir
    dirs = [gitdir.resolve()]
    try:
        common = (gitdir / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return dirs
    if common:
        dirs.append((gitdir / common).resolve())
    return dirs


def _ro_mount(host: Path, target: str) -> list[str]:
    return ["-v", f"{host}:{target}:ro"]


def git_protect_mounts(workspace: Path) -> list[str]:
    """``docker run`` args that mount ``.git`` read-only over the rw workspace mount.

    A prompt-injected command in the guard could otherwise plant ``.git/hooks/*`` (also in a submodule) or set
    ``core.fsmonitor`` / ``core.sshCommand`` in a config; that code would run on the HOST at the user's next git
    command. A symlinked ``.git`` is not mounted (nothing safe to mount); nothing is mounted when there is none."""
    git = Path(workspace) / ".git"
    if git.is_symlink():
        return []
    if git.is_dir():
        return _ro_mount(git, "/workspace/.git")
    if git.is_file():
        args = _ro_mount(git, "/workspace/.git")
        for d in _gitdir_of(git):
            if d.is_dir() and str(d).startswith("/"):  # a host path the container can also name
                args += _ro_mount(d, str(d))
        return args
    return []


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return _ABSENT


def git_identity(workspace: Path) -> dict[str, Any]:
    """What identifies the ``.git`` of ``workspace`` right now."""
    git = Path(workspace) / ".git"
    if not os.path.lexists(git):
        return {"state": _ABSENT}
    try:
        st = git.stat()
    except OSError:
        return {"state": "unreadable"}
    gitdir = git if git.is_dir() else None
    hooks = ""
    if gitdir is not None and (gitdir / "hooks").is_dir():
        hooks = ",".join(sorted(p.name for p in (gitdir / "hooks").iterdir() if not p.name.endswith(".sample")))
    return {
        "state": "present", "real": os.path.realpath(git), "dev": st.st_dev, "ino": st.st_ino,
        "symlink": git.is_symlink(), "config": _file_hash(git / "config") if gitdir else _file_hash(git),
        "hooks": hashlib.sha256(hooks.encode()).hexdigest(),
    }


_recorded: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _key(workspace: Path) -> str:
    return os.path.normcase(os.path.realpath(workspace))


def record_git_identity(workspace: Path) -> None:
    """Remember ``.git`` of ``workspace`` as it is at session start (call before the guard starts). The first
    record wins: a guard restart must not accept a ``.git`` the container changed meanwhile."""
    ident = git_identity(workspace)
    with _lock:
        _recorded.setdefault(_key(workspace), ident)


def forget_git_identity(workspace: Path) -> None:
    with _lock:
        _recorded.pop(_key(workspace), None)


def check_git_identity(cwd: Path) -> str | None:
    """None when a host git command in ``cwd`` is fine; else the reason to refuse it.

    Only workspaces recorded by a started guard are checked (a plain host session has no container to fear)."""
    here = os.path.normcase(os.path.realpath(cwd))
    with _lock:
        items = list(_recorded.items())
    for key, before in items:
        if here != key and not here.startswith(key.rstrip(os.sep) + os.sep):
            continue
        now = git_identity(Path(key))
        if now != before:
            return (f"refusing to run git: .git in {key} changed since the Docker guard started "
                    f"(was {before.get('state')}, config/inode/hooks differ). A command in the container may have "
                    "replaced it. Inspect .git by hand, then restart ai-rex.")
    return None
