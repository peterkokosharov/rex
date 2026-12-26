# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""Copy-in of the guard copy mode: which workspace files go into the engine volume, the limits, and the tar
stream (design 2026-12-01, section 2).

In a git repository the list is ``git ls-files -co --exclude-standard`` (tracked plus untracked-not-ignored), so
ignored files such as ``.env`` stay out. Every ``.git`` spelling and the real git dir are dropped. Symlinks,
special files and names the way back would refuse are skipped with a note. Limits refuse the start, they never
trim silently.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rexlib.proc import safe_which
from .copynames import check_member_name, has_git_component
from .copyvol import CopyError

_WALK_SKIP = frozenset({"node_modules", ".venv", "venv", "__pycache__", "target", "build", "dist", ".tox",
                        ".mypy_cache"})
_GIT_TIMEOUT = 60
_CHUNK = 1 << 16
_NOTE_NAMES = 5


@dataclass(frozen=True)
class CopySettings:
    """The ``docker_guard`` copy-mode numbers (config keys in ``config/guardfields.py``)."""

    max_files: int = 50_000
    max_bytes: int = 1 << 30
    timeout: float = 120.0
    sync_max_file_bytes: int = 4 << 20
    sync_max_bytes: int = 500 << 20
    sync_max_deletes: int = 50
    sync_mode: str = "turn"
    keep_sessions: int = 10
    keep_days: int = 7
    read_only: tuple[str, ...] = ()
    read_only_except: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, section: dict[str, Any]) -> "CopySettings":
        d = cls()
        return cls(
            max_files=int(section.get("copy_max_files", d.max_files)),
            max_bytes=int(section.get("copy_max_bytes", d.max_bytes)),
            timeout=float(section.get("copy_timeout", d.timeout)),
            sync_max_file_bytes=int(section.get("sync_max_file_bytes", d.sync_max_file_bytes)),
            sync_max_bytes=int(section.get("sync_max_bytes", d.sync_max_bytes)),
            sync_max_deletes=int(section.get("sync_max_deletes", d.sync_max_deletes)),
            sync_mode=str(section.get("sync", d.sync_mode)),
            keep_sessions=int(section.get("copy_keep_sessions", d.keep_sessions)),
            keep_days=int(section.get("copy_keep_days", d.keep_days)),
            read_only=tuple(p.casefold() for p in _paths(section, "read_only")),
            read_only_except=_paths(section, "read_only_except"),
        )

    def is_read_only(self, path: str) -> bool:
        """True for a listed path and everything below it, in any letter case; not for a file named in the exceptions."""
        return path not in self.read_only_except and any(f"{path}/".casefold().startswith(f"{p}/") for p in self.read_only)


def _paths(section: dict[str, Any], key: str) -> tuple[str, ...]:
    """A ``docker_guard`` list of plain paths relative to the workspace, with ``/`` or ``\\`` and an optional ``./``.
    A wrong entry is an error that names it, never skipped."""
    value = section.get(key) or []
    names = [v.replace("\\", "/").removeprefix("./").rstrip("/") if isinstance(v, str) else "" for v in value
             ] if isinstance(value, list) else [""]
    bad = [repr(v) for v, n in zip(value if isinstance(value, list) else [value], names) if check_member_name(n)]
    if bad:
        raise ValueError(f"docker_guard.{key} must be a list of paths relative to the workspace, without '..'; "
                         f"wrong: {', '.join(bad)}")
    return tuple(names)


def _in_any_case(workspace: Path, name: str) -> bool:
    found = [workspace]
    for part in name.casefold().split("/"):
        found = [d / e for d in found if d.is_dir() for e in os.listdir(d) if e.casefold() == part]
    return bool(found)


def check_read_only(workspace: Path, settings: CopySettings) -> None:
    """A ``read_only`` entry that names nothing (a typo, a pattern) would protect nothing without a word, so the copy
    does not start. An exception may name a file that is not there yet, but no pattern."""
    bad = [p for p in settings.read_only if not _in_any_case(workspace, p)]
    bad += [e for e in settings.read_only_except if ("*" in e or "?" in e) and not _in_any_case(workspace, e)]
    if bad:
        raise CopyError(f"docker_guard.read_only / read_only_except: nothing in the workspace is named "
                        f"{', '.join(bad)}. Use plain paths that exist (no patterns such as * or **).")


@dataclass(frozen=True)
class HostState:
    """What the host file looked like when rex last loaded or wrote it."""

    size: int
    mtime_ns: int
    sha256: str


@dataclass
class CopyPlan:
    files: list[str] = field(default_factory=list)
    total_bytes: int = 0
    notes: list[str] = field(default_factory=list)
    unchanged: int = 0  # files left out of ``files`` because they are as ``known`` says


def link_like(path: Path) -> bool:
    """A symlink, junction or other reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def linked_parent(workspace: Path, name: str, seen: dict[str, bool]) -> bool:
    """True when a folder above ``name`` is a link: the path then names a file somewhere else. ``seen`` keeps the
    answer per folder, for one pass over many names."""
    parts = name.split("/")
    for i in range(1, len(parts)):
        folder = "/".join(parts[:i])
        if folder not in seen:
            seen[folder] = link_like(workspace / folder)
        if seen[folder]:
            return True
    return False


def _size_if_same(path: Path, state: HostState | None) -> int | None:
    """The size when ``path`` is still the plain file ``state`` describes (stat only), else None."""
    if state is None:
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return None
    same = stat.S_ISREG(st.st_mode) and (st.st_size, st.st_mtime_ns) == (state.size, state.mtime_ns)
    return st.st_size if same else None


def _git_env(workspace: Path) -> tuple[str | None, dict[str, str]]:
    from ..git import ALWAYS_CONFIG, git_env  # lazy: tools.git imports this package
    return safe_which("git", exclude=(workspace,)), git_env(list(ALWAYS_CONFIG), read_only=True)


def _git_run(workspace: Path, args: list[str]) -> bytes | None:
    git, env = _git_env(workspace)
    if git is None:
        return None
    try:
        done = subprocess.run([git, *args], executable=git, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=_GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def git_dirs(workspace: Path) -> list[Path]:
    """The real git dir and the common dir of the repository holding ``workspace`` (resolved; empty when none).
    A symlinked ``.git`` whose target lies inside the workspace is found this way."""
    out = _git_run(workspace, ["rev-parse", "--absolute-git-dir", "--git-common-dir"])
    if out is None:
        return []
    dirs: list[Path] = []
    for line in out.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            path = Path(line) if os.path.isabs(line) else workspace / line
            dirs.append(Path(os.path.realpath(path)))
    return dirs


def _walk_names(workspace: Path) -> list[str]:
    names: list[str] = []
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in _WALK_SKIP and not has_git_component(d)]
        rel_root = Path(root).relative_to(workspace)
        names.extend((rel_root / f).as_posix() for f in files)
    return names


def listed_names(workspace: Path) -> list[str]:
    """Candidate relative names: git's list in a repository, else a walk with the fixed skip list."""
    out = _git_run(workspace, ["ls-files", "-z", "-co", "--exclude-standard"])
    if out is None:
        return _walk_names(workspace)
    names: list[str] = []
    for raw in out.split(b"\0"):
        if not raw:
            continue
        try:
            names.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            names.append("\udcff")  # refused by the name rules below, noted like any other
    return names


def _inside(path: Path, parents: list[Path]) -> bool:
    return any(path == p or p in path.parents for p in parents)


def _skip_reason(workspace: Path, name: str, gitdirs: list[Path], linked: dict[str, bool]) -> str | None:
    """Why ``name`` is not copied (None: copy it). ``.git`` spellings are skipped without a reason (always)."""
    if has_git_component(name):
        return ""
    problem = check_member_name(name)
    if problem:
        return problem
    full = workspace / name
    if linked_parent(workspace, name, linked):
        return "below a symlink or junction"
    try:
        mode = os.lstat(full).st_mode
    except OSError:
        return ""  # listed as tracked but gone from disk
    if not stat.S_ISREG(mode):
        return "not a regular file (symlink or special file)"
    if _inside(Path(os.path.realpath(full)), gitdirs):
        return ""
    return None


def plan_copy(workspace: Path, settings: CopySettings, known: dict[str, HostState] | None = None) -> CopyPlan:
    """The file list, sizes and notes; raises :class:`CopyError` above ``max_files`` / ``max_bytes``. A file as
    ``known`` describes it (size and time) counts in the limits but is not checked again or listed."""
    gitdirs = git_dirs(workspace)
    plan = CopyPlan()
    skipped: dict[str, list[str]] = {}
    linked: dict[str, bool] = {}
    for name in sorted(set(listed_names(workspace))):
        size = _size_if_same(workspace / name, known.get(name)) if known else None
        if size is not None:
            plan.unchanged += 1
            plan.total_bytes += size
            continue
        reason = _skip_reason(workspace, name, gitdirs, linked)
        if reason is None:
            plan.files.append(name)
            plan.total_bytes += os.lstat(workspace / name).st_size
        elif reason:
            skipped.setdefault(reason, []).append(name)
    _check_limits(plan, settings)
    for reason, names in skipped.items():
        shown = ", ".join(n.encode("ascii", "backslashreplace").decode() for n in names[:_NOTE_NAMES])
        plan.notes.append(f"not copied ({reason}): {len(names)} file(s), e.g. {shown}")
    return plan


def _check_limits(plan: CopyPlan, settings: CopySettings) -> None:
    count = len(plan.files) + plan.unchanged
    if count > settings.max_files:
        raise CopyError(f"the workspace has {count} files to copy; the limit is {settings.max_files} "
                        "(docker_guard.copy_max_files). Start rex in a smaller folder or raise the limit yourself.")
    if plan.total_bytes > settings.max_bytes:
        raise CopyError(f"the files to copy are {plan.total_bytes} bytes; the limit is {settings.max_bytes} "
                        "(docker_guard.copy_max_bytes). Start rex in a smaller folder or raise the limit yourself.")


class _HashingReader:
    """Reads a file and hashes exactly the bytes handed to the tar writer."""

    def __init__(self, fileobj: Any) -> None:
        self._f = fileobj
        self.digest = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data: bytes = self._f.read(size)
        self.digest.update(data)
        return data


def _tar_info(name: str, st: os.stat_result) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = st.st_size
    info.mode = 0o755 if st.st_mode & 0o111 else 0o644
    info.mtime = int(st.st_mtime)
    info.uid = info.gid = 1000
    info.uname = info.gname = ""
    return info


def _add_one(tar: tarfile.TarFile, workspace: Path, name: str, baseline: dict[str, HostState]) -> bool:
    """Add one file; False (nothing written) when it cannot be opened. A file that shrinks while it is read would
    leave a broken archive, so that is a :class:`CopyError`."""
    try:
        f = open(workspace / name, "rb")
    except OSError:
        return False
    with f:
        st = os.fstat(f.fileno())
        reader = _HashingReader(f)
        try:
            tar.addfile(_tar_info(name, st), reader)  # type: ignore[arg-type]
        except OSError as e:
            raise CopyError(f"{name} changed while it was copied ({e}); run rex again") from None
    baseline[name] = HostState(st.st_size, st.st_mtime_ns, reader.digest.hexdigest())
    return True


def write_copy_tar(workspace: Path, plan: CopyPlan, stream: Any, baseline: dict[str, HostState],
                   timeout: float) -> None:
    """Write the tar of ``plan`` to ``stream``; fills ``baseline`` with the host state of every file written."""
    deadline = time.monotonic() + timeout
    with tarfile.open(fileobj=stream, mode="w|", format=tarfile.PAX_FORMAT) as tar:
        for name in plan.files:
            if time.monotonic() > deadline:
                raise CopyError(f"copying the workspace took longer than {timeout:g}s (docker_guard.copy_timeout)")
            if not _add_one(tar, workspace, name, baseline):
                plan.notes.append(f"not copied (unreadable): {name}")
