# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Watch the git control files of the host while the Docker guard runs (audit 2026-11-30, finding 1).

The guard mounts ``.git`` read-only over the rw workspace. On a case-insensitive host (Windows, macOS) the same
host folder is also reachable as ``/workspace/.GIT``, past that mount. So the files that make git run code on the
host are snapshotted when the guard starts and compared after EVERY guard call and before every git command of
rex: ``.git/config`` (and ``config.worktree``), ``.git/hooks/*``, ``.git/info/*``, the ``core.hooksPath`` folder
inside the workspace and the gitfile of a worktree. On a change the snapshot bytes are written back (files that
were added are removed), the session's guard tools are stopped and the error names the files.

Deliberately NOT watched: ``.git/HEAD``, refs, objects, the index (the user's own checkout and commits change
them and none of them runs code). Trade-off: a ``git config`` or ``git push -u`` that YOU run in another terminal
during the session changes ``.git/config`` and is reverted as well; restart rex to accept such a change.

Also here: a cheap scan for a ``.git`` that appeared below the root after the start (a nested repository planted
by a command), and a warning list of the worktree files that hook managers read (pre-commit, lefthook, husky,
``package.json``...), which no mount can protect.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
from pathlib import Path

from .gitprotect import (SCAN_CAPPED, check_git_identity, gitdir_of, hooks_path_target, repo_config_dirs,
                         walk_finds_nested, workspace_key)

# Worktree files that hook managers or build tools read and run at the user's next commit.
HOOK_MANAGER_FILES = (".pre-commit-config.yaml", "lefthook.yml", ".lefthook.yml", "lefthook.yaml",
                      ".lefthook.yaml", "package.json", "Makefile", ".envrc")
_CONTROL_FILES = ("config", "config.worktree")
_LINK = b"symlink:"


class GuardTampered(RuntimeError):
    """The git control files changed during the guard session; the message names them."""


def host_is_case_insensitive(workspace: Path) -> bool:
    """True when ``.GIT`` names the existing ``.git`` of ``workspace`` (Windows, macOS): the read-only mount then
    does not cover the case variants. False without a ``.git`` or on a case-sensitive file system."""
    git = Path(workspace) / ".git"
    return git.exists() and (Path(workspace) / ".GIT").exists()


def _entry(path: Path) -> tuple[bytes, int] | None:
    """(content, mode) of one file; a symlink as ``symlink:<target>``; None when it cannot be read."""
    try:
        if path.is_symlink():
            return _LINK + os.readlink(path).encode(errors="replace"), 0
        return path.read_bytes(), path.stat().st_mode & 0o777
    except OSError:
        return None


def _add_tree(files: dict[str, tuple[bytes, int]], root: Path, skip_samples: bool) -> None:
    """Add every file below ``root`` (a symlink in place of ``root`` counts as one entry)."""
    if root.is_symlink():
        entry = _entry(root)
        if entry:
            files[str(root)] = entry
        return
    for dirpath, dirs, names in os.walk(root):
        for d in list(dirs):
            if (Path(dirpath) / d).is_symlink():  # a link to a folder is one entry, never followed
                dirs.remove(d)
                names.append(d)
        for name in names:
            if skip_samples and name.endswith(".sample"):
                continue
            entry = _entry(Path(dirpath) / name)
            if entry:
                files[str(Path(dirpath) / name)] = entry


def _control_files(workspace: Path) -> dict[str, tuple[bytes, int]]:
    """Every watched file of the host repo: path -> (content, mode). Absent folders contribute nothing."""
    ws = Path(workspace)
    files: dict[str, tuple[bytes, int]] = {}
    git = ws / ".git"
    if git.is_file():
        entry = _entry(git)
        if entry:
            files[str(git)] = entry
    gitdirs = [git] if git.is_dir() and not git.is_symlink() else gitdir_of(git) if git.is_file() else []
    for d in gitdirs:
        for name in _CONTROL_FILES:
            entry = _entry(d / name)
            if entry:
                files[str(d / name)] = entry
        _add_tree(files, d / "hooks", skip_samples=True)
        _add_tree(files, d / "info", skip_samples=False)
    target = hooks_path_target(ws, repo_config_dirs(ws))
    if target is not None and target.exists():
        _add_tree(files, target.parent if target.name == "_" else target, skip_samples=False)
    return files


def _manager_hashes(workspace: Path) -> dict[str, str]:
    """Content hashes of the files that hook managers read (see ``HOOK_MANAGER_FILES``) and of ``.husky/**``."""
    found: dict[str, tuple[bytes, int]] = {}
    for name in HOOK_MANAGER_FILES:
        entry = _entry(Path(workspace) / name)
        if entry:
            found[str(Path(workspace) / name)] = entry
    _add_tree(found, Path(workspace) / ".husky", skip_samples=False)
    return {p: hashlib.sha256(e[0]).hexdigest() for p, e in found.items()}


def _remove(path: Path) -> None:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
    except OSError:
        pass


def _write_back(path: Path, content: bytes, mode: int) -> None:
    """Put ``content`` back at ``path``; a parent that was swapped for a link is replaced by a real folder."""
    for parent in reversed(path.parents):
        if parent.is_symlink():
            _remove(parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.is_dir():
        _remove(path)
    if content.startswith(_LINK):
        os.symlink(content[len(_LINK):].decode(errors="replace"), path)
        return
    path.write_bytes(content)
    try:
        os.chmod(path, mode or 0o644)
    except OSError:
        pass


class GitWatch:
    """Snapshot of the control files of one workspace; ``check`` compares, restores and reports."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace)
        self.tampered: str | None = None
        self._lock = threading.Lock()
        self._files = _control_files(self.workspace)
        self._managers = _manager_hashes(self.workspace)
        self._warned: set[str] = set()

    def _diff(self, now: dict[str, tuple[bytes, int]]) -> list[str]:
        out = [f"{p} (changed)" for p, e in now.items() if p in self._files and self._files[p] != e]
        out += [f"{p} (added)" for p in now if p not in self._files]
        out += [f"{p} (removed)" for p in self._files if p not in now]
        return sorted(out)

    def _restore(self, now: dict[str, tuple[bytes, int]]) -> None:
        for path in now:
            if path not in self._files:
                _remove(Path(path))
        for path, (content, mode) in self._files.items():
            if now.get(path) != (content, mode):
                try:
                    _write_back(Path(path), content, mode)
                except OSError:
                    pass

    def check(self, deep: bool = False) -> str | None:
        """None when nothing changed; else the loud error text (the files are already put back). ``deep`` also
        scans for a ``.git`` planted below the root. Once tampered, always the same text."""
        with self._lock:
            if self.tampered:
                return self.tampered
            problems: list[str] = []
            now = _control_files(self.workspace)
            changed = self._diff(now)
            if changed:
                self._restore(now)
                left = self._diff(_control_files(self.workspace))
                problems += changed + [f"{p} could NOT be restored" for p in left]
            if (identity := check_git_identity(self.workspace)) is not None:
                problems.append(identity)
            if deep and (nested := self._nested()) is not None:
                problems.append(f"{nested} (a repository appeared below the workspace root; remove it by hand)")
            if problems:
                self.tampered = _message(problems)
            return self.tampered

    def _nested(self) -> str | None:
        found = walk_finds_nested(self.workspace)
        return None if found in (None, SCAN_CAPPED) else found

    def manager_warning(self) -> str | None:
        """A warning naming hook-manager files that changed since the start (reported once per file set)."""
        now = _manager_hashes(self.workspace)
        names = sorted(p for p in set(now) | set(self._managers) if now.get(p) != self._managers.get(p))
        key = "\n".join(names)
        if not names or key in self._warned:
            return None
        self._warned.add(key)
        return ("WARNING: files that git hook managers (pre-commit, lefthook, husky, package.json scripts, make) "
                "read and run at your next commit changed during this session; review them before you commit "
                "(or commit with --no-verify): " + ", ".join(names))


def _message(problems: list[str]) -> str:
    return ("SECURITY: git control files on the host changed during the Docker guard session: "
            + "; ".join(problems) + ". Changed files were restored from the start-of-session snapshot and added "
            "ones removed. The guard tools of this session are stopped. A command in the container probably "
            "reached .git through another letter case (.GIT) on a case-insensitive file system. Inspect the "
            "repository, then restart rex.")


_watches: dict[str, GitWatch] = {}
_registry_lock = threading.Lock()


def start_watch(workspace: Path) -> GitWatch:
    """Snapshot ``workspace`` for this session (call before the guard starts). The first snapshot wins: a guard
    restart must not accept what the container changed meanwhile."""
    key = workspace_key(workspace)
    with _registry_lock:
        watch = _watches.get(key)
        if watch is None:
            watch = _watches[key] = GitWatch(workspace)
        return watch


def stop_watch(workspace: Path) -> None:
    with _registry_lock:
        _watches.pop(workspace_key(workspace), None)


def rearm_watch(workspace: Path) -> None:
    """Snapshot again after an explicit user command (``/local on``). Only for a watched workspace."""
    with _registry_lock:
        if workspace_key(workspace) not in _watches:
            return
        _watches[workspace_key(workspace)] = GitWatch(workspace)


def check_before_git(cwd: Path) -> str | None:
    """The refusal text when a watched workspace holding ``cwd`` was tampered with (deep check, before a rex git
    command); None when all is well or no guard watches ``cwd``."""
    here = os.path.normcase(os.path.realpath(cwd))
    with _registry_lock:
        items = list(_watches.items())
    for key, watch in items:
        if here == key or here.startswith(key.rstrip(os.sep) + os.sep):
            problem = watch.check(deep=True)
            if problem:
                return problem
    return None


def report(message: str | None) -> None:
    """Print a loud notice on stderr."""
    if message:
        sys.stderr.write(f"\nai-rex: {message}\n")
        sys.stderr.flush()


def session_end_report() -> None:
    """At the end of a session (called by the app, never by an exit hook of this library): one last deep check of
    every watched workspace, then the warning about changed hook-manager files. Prints on stderr; raises nothing."""
    with _registry_lock:
        watches = list(_watches.values())
    for watch in watches:
        if watch.tampered or not watch.workspace.is_dir():
            continue  # a tamper was already reported loudly when it happened
        problem = watch.check(deep=True)
        report(problem or watch.manager_warning())
