# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Keep the host's ``.git`` out of reach of the Docker guard (review 2026-11-30 #4).

Guard mode does NOT support repositories with submodules or nested repositories: ``unsupported_repo_reason``
refuses to start it (a ``.gitmodules`` file, a gitlink in the index or a nested ``.git`` file or folder). It also
refuses when the scan hit its directory cap (nested repositories cannot be ruled out), when ``.git`` is a symlink
and when ``core.hooksPath`` names a folder inside the workspace that does not exist yet.

Letter case: on a case-insensitive host the mounts below do NOT cover ``.GIT``; ``gitwatch`` snapshots and
restores the control files for that (and as defence in depth everywhere).

1. ``git_protect_mounts``: the WHOLE ``.git`` directory (or, for a gitfile, the gitfile and the directory it
   points to, plus a worktree's common dir) is mounted read-only over the rw workspace mount, and so is a
   ``core.hooksPath`` that points inside the workspace (husky: ``.husky/_``). Git writes (add, commit, checkout)
   are therefore not done in the container but on the host.
2. ``record_git_identity`` / ``check_git_identity``: a mount point cannot be renamed on Linux (EBUSY), but if there
   was no ``.git`` at session start the container could create one, and a symlinked ``.git`` is not mounted. The
   host records the identity of ``.git`` when the guard starts and refuses to run a host git command when it
   changed. A real ``.git`` directory is mounted read-only, so only its real path and device/inode are compared
   (a host-side ``git config``, ``git remote add`` or a new hook must not block the tool). The symlink case also
   compares config and hook CONTENTS. ``rearm_git_identity`` records again after an explicit user command.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

_ABSENT = "absent"
_NESTED_WALK_LIMIT = 50000  # directories looked at when searching for submodules and nested repositories
SCAN_CAPPED = "<scan limit reached>"  # walk_finds_nested: the cap was hit, so nested repositories are not ruled out
_SECTION = re.compile(r'\[\s*([^\s\]"]+)')
_HOOKS_PATH = re.compile(r"hookspath\s*=\s*(.*)$", re.IGNORECASE)


def gitdir_of(git: Path) -> list[Path]:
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


def hooks_path_target(workspace: Path, config_dirs: list[Path]) -> Path | None:
    """The ``core.hooksPath`` folder of the repo config when it lies inside the workspace (outside ``.git``), as
    a path that may not exist yet; else None."""
    for d in config_dirs:
        value = _config_hooks_path(d / "config")
        if not value:
            continue
        target = Path(value) if os.path.isabs(value) else Path(workspace) / value
        rel = _inside(workspace, target)
        if rel is None or rel == ".git" or rel.startswith(".git/"):
            continue
        return target
    return None


def _hooks_path_mounts(workspace: Path, config_dirs: list[Path]) -> list[str]:
    """Read-only mount for ``core.hooksPath`` of the repo config when it points inside the workspace."""
    target = hooks_path_target(workspace, config_dirs)
    if target is None or not target.is_dir():
        return []
    rel = _inside(workspace, target)
    mounts = _ro_mount(target.resolve(), f"/workspace/{rel}")
    if target.name == "_":  # husky v9: the stubs in ``.husky/_`` run ``.husky/<hook>``, so mount that too
        parent = _inside(workspace, target.resolve().parent)
        if parent is not None and not parent.startswith(".git"):
            mounts = _ro_mount(target.resolve().parent, f"/workspace/{parent}") + mounts
    return mounts


def repo_config_dirs(workspace: Path) -> list[Path]:
    """Directories whose ``config`` file is the repo config: the ``.git`` folder, or for a gitfile the gitdir and
    the common dir (the order git reads them); empty without a ``.git`` or for a symlink."""
    git = Path(workspace) / ".git"
    if git.is_symlink():
        return []
    if git.is_dir():
        return [git]
    return list(reversed(gitdir_of(git))) if git.is_file() else []


def git_protect_mounts(workspace: Path) -> list[str]:
    """``docker run`` args that mount the root ``.git`` read-only over the rw workspace mount.

    A prompt-injected command in the guard could otherwise plant ``.git/hooks/*`` or set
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
        dirs = gitdir_of(git)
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


def walk_finds_nested(workspace: Path) -> str | None:
    """One walk (capped at ``_NESTED_WALK_LIMIT`` directories): the first ``.gitmodules`` or nested ``.git`` (file
    or folder) below the root, as a workspace-relative path; ``SCAN_CAPPED`` when the cap was reached before the
    whole tree was seen; None when the whole tree holds none."""
    root = str(workspace)
    seen = 0
    for dirpath, dirs, files in os.walk(root):
        seen += 1
        if seen > _NESTED_WALK_LIMIT:
            return SCAN_CAPPED
        top = os.path.normcase(dirpath) == os.path.normcase(root)
        here = "" if top else Path(os.path.relpath(dirpath, root)).as_posix() + "/"
        if ".gitmodules" in files:
            return here + ".gitmodules"
        if not top and (".git" in dirs or ".git" in files):
            return here + ".git"
        if ".git" in dirs:
            dirs.remove(".git")
    return None


def _has_gitlink(workspace: Path) -> bool:
    """True when the index of the root repository holds a gitlink (mode 160000, a submodule). Run on the host
    before the container starts, with fsmonitor and hooks off; no git or no repository: False."""
    from ..procutil import safe_which
    git = safe_which("git", exclude=(workspace,))
    if git is None:
        return False
    try:
        p = subprocess.run([git, "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
                            "ls-files", "-s"], executable=git, cwd=workspace, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and any(line.startswith("160000 ") for line in p.stdout.splitlines())


UNSUPPORTED_MESSAGE = ("guard mode does not support submodules or nested repositories yet; options: run in a clone "
                       "without submodules, or use local mode at your own risk")
CAPPED_MESSAGE = (f"guard mode refuses this workspace: the scan for submodules and nested repositories stopped "
                  f"after {_NESTED_WALK_LIMIT} directories, so a nested repository cannot be ruled out; use a "
                  "smaller workspace (workspace_mount), or local mode at your own risk")
SYMLINK_MESSAGE = ("guard mode refuses this workspace: .git is a symbolic link, so it cannot be mounted read-only; "
                   "use a real .git folder, or local mode at your own risk")


def _missing_hooks_reason(workspace: Path) -> str | None:
    """Refusal when ``core.hooksPath`` names a folder inside the workspace that does not exist yet: the container
    could create it and plant hooks there, which would run on the host at the user's next git command."""
    target = hooks_path_target(workspace, repo_config_dirs(workspace))
    if target is None or target.is_dir():
        return None
    return (f"guard mode refuses this workspace: core.hooksPath points to {_inside(workspace, target)}, which does "
            "not exist yet, so it cannot be mounted read-only (a command in the container could plant a hook "
            "there); create the folder (for husky: run the install step), unset core.hooksPath, or use local "
            "mode at your own risk")


def unsupported_repo_reason(workspace: Path) -> str | None:
    """The refusal message when the guard cannot protect ``workspace`` (submodules or nested repositories, a scan
    that hit its cap, a symlinked ``.git``, a ``core.hooksPath`` folder that does not exist), else None."""
    workspace = Path(workspace)
    if (workspace / ".git").is_symlink():
        return SYMLINK_MESSAGE
    found = walk_finds_nested(workspace)
    if found == SCAN_CAPPED:
        return CAPPED_MESSAGE
    if found is None and _has_gitlink(workspace):
        found = "gitlink in the index"
    if found:
        return f"{UNSUPPORTED_MESSAGE} (found: {found})"
    return _missing_hooks_reason(workspace)


_recorded: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def workspace_key(workspace: Path) -> str:
    return os.path.normcase(os.path.realpath(workspace))


def record_git_identity(workspace: Path) -> None:
    """Remember ``.git`` of ``workspace`` as it is at session start (call before the guard starts). The first
    record wins: a guard restart must not accept a ``.git`` the container changed meanwhile."""
    snapshot = git_identity(workspace)
    with _lock:
        _recorded.setdefault(workspace_key(workspace), snapshot)


def forget_git_identity(workspace: Path) -> None:
    with _lock:
        _recorded.pop(workspace_key(workspace), None)


def rearm_git_identity(workspace: Path) -> None:
    """Record again after an explicit user command: the user takes responsibility for the current ``.git``.
    Only for a workspace that a guard has recorded."""
    with _lock:
        if workspace_key(workspace) not in _recorded:
            return
    forget_git_identity(workspace)
    record_git_identity(workspace)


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
                    f"(was {before.get('state')}, now {now.get('state')}; path, inode or symlink contents differ). "
                    "A command in the container may have replaced it. Inspect .git by hand, then restart rex.")
    return None
