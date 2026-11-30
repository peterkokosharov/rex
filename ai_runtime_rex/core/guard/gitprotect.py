# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Keep the host's ``.git`` out of reach of the Docker guard (review 2026-11-30 #4).

Three layers:

1. ``git_protect_mounts``: the WHOLE ``.git`` directory (or, for a gitfile, the gitfile and the directory it
   points to, plus a worktree's common dir) is mounted read-only over the rw workspace mount, and so is a
   ``core.hooksPath`` that points inside the workspace (husky: ``.husky/_``). Hooks, config, submodule hooks
   (``.git/modules/*``) and a missing ``hooks`` folder are all covered; git writes (add, commit, checkout) are
   therefore not done in the container but on the host.
2. ``record_git_identity`` / ``check_git_identity``: a mount point cannot be renamed on Linux (EBUSY), but if there
   was no ``.git`` at session start the container could create one, and a symlinked ``.git`` is not mounted. The
   host records the identity of ``.git`` when the guard starts and refuses to run a host git command when it
   changed. A real ``.git`` directory is mounted read-only, so only its real path and device/inode are compared
   (a host-side ``git config``, ``git remote add`` or a new hook must not block the tool). The symlink case also
   compares config and hook CONTENTS. The host git tool also refuses to run inside a nested repository
   (``sub/.git``) that did not exist at guard start. ``rearm_git_identity`` records again after an explicit user
   command (``/local on``).
3. Submodule gitfiles (``sub/.git``) and ``.gitmodules`` found at any depth are mounted read-only too, and the host
   refuses git when a gitfile changed or a new one appeared since guard start (review 2026-11-30 round 2).
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path
from typing import Any

_ABSENT = "absent"
_NESTED_WALK_LIMIT = 50000  # directories looked at when recording nested repositories
_SECTION = re.compile(r'\[\s*([^\s\]"]+)')
_HOOKS_PATH = re.compile(r"hookspath\s*=\s*(.*)$", re.IGNORECASE)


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


def _inside(workspace: Path, path: Path) -> str | None:
    """``path`` relative to ``workspace`` in POSIX form when it lies inside it (and is not the root), else None."""
    try:
        rel = path.resolve().relative_to(Path(workspace).resolve())
    except (ValueError, OSError):
        return None
    return rel.as_posix() if rel.parts else None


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


def _hooks_path_mounts(workspace: Path, config_dirs: list[Path]) -> list[str]:
    """Read-only mount for ``core.hooksPath`` of the repo config when it points inside the workspace."""
    for d in config_dirs:
        value = _config_hooks_path(d / "config")
        if not value:
            continue
        target = Path(value) if os.path.isabs(value) else Path(workspace) / value
        rel = _inside(workspace, target)
        if rel is None or rel == ".git" or rel.startswith(".git/") or not target.is_dir():
            continue
        mounts = _ro_mount(target.resolve(), f"/workspace/{rel}")
        if target.name == "_":  # husky v9: the stubs in ``.husky/_`` run ``.husky/<hook>``, so mount that too
            parent = _inside(workspace, target.resolve().parent)
            if parent is not None and not parent.startswith(".git"):
                mounts = _ro_mount(target.resolve().parent, f"/workspace/{parent}") + mounts
        return mounts
    return []


def git_protect_mounts(workspace: Path) -> list[str]:
    """``_root_mounts`` plus read-only mounts of every submodule gitfile and ``.gitmodules`` below the root."""
    return _root_mounts(workspace) + _nested_mounts(Path(workspace))


def _nested_mounts(workspace: Path) -> list[str]:
    """A submodule's ``sub/.git`` gitfile is a plain file in the rw workspace: the container could repoint it at a
    planted directory with ``core.fsmonitor`` and the host ``git status`` would run it. Mount every gitfile found
    at any depth (and ``.gitmodules``, which names the submodule paths) read-only; also a gitdir they name that
    lies inside the workspace outside the root ``.git`` (that one is already read-only)."""
    _repos, gitfiles, modules = _scan(workspace)
    args: list[str] = []
    done: set[Path] = set()
    for rel in sorted(gitfiles) + sorted(modules):
        host = workspace / rel
        args += _ro_mount(host, f"/workspace/{rel}")
        if rel.endswith(".gitmodules"):
            continue
        for d in _gitdir_of(host):
            drel = _inside(workspace, d)
            if drel is None or not d.is_dir() or d in done or drel == ".git" or drel.startswith(".git/"):
                continue
            done.add(d)
            args += _ro_mount(d, f"/workspace/{drel}")
    return args


def _root_mounts(workspace: Path) -> list[str]:
    """``docker run`` args that mount the root ``.git`` read-only over the rw workspace mount.

    A prompt-injected command in the guard could otherwise plant ``.git/hooks/*`` (also in a submodule) or set
    ``core.fsmonitor`` / ``core.sshCommand`` in a config; that code would run on the HOST at the user's next git
    command. A ``core.hooksPath`` inside the workspace is mounted read-only too. A symlinked ``.git`` is not
    mounted (nothing safe to mount); nothing is mounted when there is none."""
    git = Path(workspace) / ".git"
    if git.is_symlink():
        return []
    if git.is_dir():
        return _ro_mount(git, "/workspace/.git") + _hooks_path_mounts(workspace, [git])
    if git.is_file():
        args = _ro_mount(git, "/workspace/.git")
        dirs = _gitdir_of(git)
        for d in dirs:
            if not d.is_dir():
                continue
            rel = _inside(workspace, d)
            if rel is not None:  # a relative gitdir inside the workspace: the container sees it under /workspace
                args += _ro_mount(d, f"/workspace/{rel}")
            elif str(d).startswith("/"):  # a host path the container can also name
                args += _ro_mount(d, str(d))
        return args + _hooks_path_mounts(workspace, list(reversed(dirs)))
    return []


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return _ABSENT


def _hook_contents_hash(hooks: Path) -> str:
    """Hash of the names and contents of the real hooks; ``*.sample`` files are ignored."""
    h = hashlib.sha256()
    try:
        for p in sorted(hooks.iterdir()):
            if not p.name.endswith(".sample") and p.is_file():
                h.update(p.name.encode() + b"\0" + _file_hash(p).encode())
    except OSError:
        pass
    return h.hexdigest()


def git_identity(workspace: Path) -> dict[str, Any]:
    """What identifies the ``.git`` of ``workspace`` right now.

    A real ``.git`` directory or gitfile is mounted read-only in the guard: real path and device/inode are enough.
    A symlink is not mounted, so its config and hook contents are compared too."""
    git = Path(workspace) / ".git"
    if not os.path.lexists(git):
        return {"state": _ABSENT}
    try:
        st = git.stat()
    except OSError:
        return {"state": "unreadable"}
    ident: dict[str, Any] = {"state": "present", "real": os.path.realpath(git), "dev": st.st_dev, "ino": st.st_ino,
                             "symlink": git.is_symlink()}
    if git.is_symlink():
        isdir = git.is_dir()
        ident["config"] = _file_hash(git / "config") if isdir else _file_hash(git)
        ident["hooks"] = _hook_contents_hash(git / "hooks") if isdir else ""
    return ident


def _scan(workspace: Path) -> tuple[frozenset[str], dict[str, str], list[str]]:
    """One walk (capped at ``_NESTED_WALK_LIMIT`` directories) below the root: the directories that hold a nested
    ``.git``, the workspace-relative gitfiles (``sub/.git`` FILES) with the hash of their content, and every
    ``.gitmodules`` (root included)."""
    repos: list[str] = []
    gitfiles: dict[str, str] = {}
    modules: list[str] = []
    seen = 0
    root = str(workspace)
    for dirpath, dirs, files in os.walk(root):
        seen += 1
        if seen > _NESTED_WALK_LIMIT:
            break
        here = Path(os.path.relpath(dirpath, root)).as_posix()
        top = os.path.normcase(dirpath) == os.path.normcase(root)
        if not top and (".git" in dirs or ".git" in files):
            repos.append(here)
        if not top and ".git" in files and os.path.isfile(os.path.join(dirpath, ".git")):
            gitfiles[f"{here}/.git"] = _file_hash(Path(dirpath) / ".git")
        if ".gitmodules" in files and not os.path.islink(os.path.join(dirpath, ".gitmodules")):
            modules.append(".gitmodules" if top else f"{here}/.gitmodules")
        if ".git" in dirs:
            dirs.remove(".git")
    return frozenset(repos), gitfiles, modules


def _nested_repos(workspace: Path) -> frozenset[str]:
    """Workspace-relative directories below the root that hold a ``.git`` (a nested, non-submodule repository)."""
    return _scan(workspace)[0]


_recorded: dict[str, tuple[dict[str, Any], frozenset[str], dict[str, str]]] = {}
_lock = threading.Lock()


def _key(workspace: Path) -> str:
    return os.path.normcase(os.path.realpath(workspace))


def record_git_identity(workspace: Path) -> None:
    """Remember ``.git`` (and the nested repos) of ``workspace`` as it is at session start (call before the guard
    starts). The first record wins: a guard restart must not accept a ``.git`` the container changed meanwhile."""
    repos, gitfiles, _modules = _scan(Path(workspace))
    snapshot = (git_identity(workspace), repos, gitfiles)
    with _lock:
        _recorded.setdefault(_key(workspace), snapshot)


def forget_git_identity(workspace: Path) -> None:
    with _lock:
        _recorded.pop(_key(workspace), None)


def rearm_git_identity(workspace: Path) -> None:
    """Record again after an explicit user command (``/local on``): the user takes responsibility for the
    current ``.git``. Only for a workspace that a guard has recorded."""
    with _lock:
        if _key(workspace) not in _recorded:
            return
    forget_git_identity(workspace)
    record_git_identity(workspace)


def _nested_refusal(key: str, here: str, known: frozenset[str]) -> str | None:
    """The reason when ``here`` lies in a nested repository that did not exist at guard start."""
    d = here
    while d != key and d.startswith(key.rstrip(os.sep) + os.sep):
        if os.path.lexists(os.path.join(d, ".git")):
            rel = Path(os.path.relpath(d, key)).as_posix()
            if not any(os.path.normcase(k) == rel for k in known):
                return (f"refusing to run git inside {rel}: a nested repository that did not exist when the Docker "
                        "guard started (the container may have created it, its hooks and config are not "
                        "read-only). Inspect it by hand, then restart ai-rex.")
        d = os.path.dirname(d)
    return None


def _gitfile_refusal(workspace: Path, before: dict[str, str]) -> str | None:
    """The reason when a gitfile (``sub/.git``) changed its content or a new one appeared since guard start: it
    may now point git at a directory the container planted (``core.fsmonitor`` there runs on the host)."""
    now = _scan(workspace)[1]
    for rel, digest in sorted(now.items()):
        if rel not in before:
            return (f"refusing to run git: a new gitfile {rel} appeared since the Docker guard started (the "
                    "container may have created it and pointed it at a planted git directory). Inspect it by hand, "
                    "then restart ai-rex or run /local on to accept the current state.")
        if before[rel] != digest:
            return (f"refusing to run git: the gitfile {rel} changed since the Docker guard started (it may now "
                    "point at a git directory the container planted). Inspect it by hand, then restart ai-rex "
                    "or run /local on to accept the current state.")
    return None


def check_git_identity(cwd: Path) -> str | None:
    """None when a host git command in ``cwd`` is fine; else the reason to refuse it.

    Only workspaces recorded by a started guard are checked (a plain host session has no container to fear)."""
    here = os.path.normcase(os.path.realpath(cwd))
    with _lock:
        items = list(_recorded.items())
    for key, (before, nested, gitfiles) in items:
        if here != key and not here.startswith(key.rstrip(os.sep) + os.sep):
            continue
        now = git_identity(Path(key))
        if now != before:
            return (f"refusing to run git: .git in {key} changed since the Docker guard started "
                    f"(was {before.get('state')}, now {now.get('state')}; path, inode or symlink contents differ). "
                    "A command in the container may have replaced it. Inspect .git by hand, then restart "
                    "ai-rex or run /local on to accept the current state.")
        reason = _nested_refusal(key, here, frozenset(os.path.normcase(n) for n in nested))
        reason = reason or _gitfile_refusal(Path(key), gitfiles)
        if reason:
            return reason
    return None
