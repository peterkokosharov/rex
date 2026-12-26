# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Host side of the guard copy mode: checks and the atomic write of one staged file (design 2026-12-01,
sections 3 and 4).

Before a byte lands, the target is checked on the real disk: no parent is a symlink, junction or reparse point,
the real path stays inside the workspace and outside the git dir, an existing target is a plain file, and on a
case-insensitive host the name matches the case of what exists. A file the user changed on the host since the
last sync is a conflict: the host file stays and the container version is saved aside. There is no host-to-copy
push in this version. A parent check and the write are not one atomic step: a host process that swaps a parent
folder for a junction in between could still redirect the write (documented, low risk, design section 3).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .changeset import Entry
from .copyin import HostState, link_like
from .copynames import has_git_component

_ON_WINDOWS = os.name == "nt"
_LOCK_WAITS = (0.05, 0.1, 0.2, 0.4)


@dataclass
class WaitBudget:
    """The seconds one sync may still spend on waiting for held files, over all of them."""

    left: float = 1.0


def _read_only(path: Path | None) -> bool:
    """A file marked read-only: waiting does not clear that."""
    try:
        return path is not None and not os.stat(path).st_mode & stat.S_IWRITE
    except OSError:
        return False


def retry_locked(action: Callable[[], object], budget: WaitBudget | None = None, target: Path | None = None) -> None:
    """On Windows a scanner or an editor can hold a file for a moment: try a few times, then let the error out."""
    budget = budget or WaitBudget()
    for wait in _LOCK_WAITS if _ON_WINDOWS and not _read_only(target) else ():
        try:
            action()
            return
        except PermissionError:
            if budget.left < wait:
                break
            budget.left -= wait
            time.sleep(wait)
    action()


@dataclass
class ApplyContext:
    """What one sync needs to know about the host."""

    workspace: Path
    baseline: dict[str, HostState]
    gitdirs: list[Path]
    aside: Path
    insensitive: bool = False
    listings: dict[str, list[str]] = field(default_factory=dict)
    waits: WaitBudget = field(default_factory=WaitBudget)


def host_is_case_insensitive(workspace: Path) -> bool:
    """True when the workspace path also exists with swapped letter case (Windows, macOS); never writes."""
    text = str(workspace)
    swapped = text.swapcase()
    if swapped != text:
        return os.path.exists(swapped)
    return sys.platform in ("win32", "darwin")


def _check_parents(workspace: Path, rel: str) -> str | None:
    cur = workspace
    for part in rel.split("/")[:-1]:
        cur = cur / part
        if not os.path.lexists(cur):
            return None  # the rest is created by us, one real folder at a time
        if link_like(cur):
            return f"parent folder {part} is a symlink or junction"
        if not cur.is_dir():
            return f"parent {part} is not a folder"
    return None


def _check_real_path(ctx: ApplyContext, rel: str) -> str | None:
    real = Path(os.path.realpath(ctx.workspace / rel))
    root = Path(os.path.realpath(ctx.workspace))
    if real != root and root not in real.parents:
        return "resolves outside the workspace"
    if any(real == g or g in real.parents for g in ctx.gitdirs) or has_git_component(real.relative_to(root).as_posix()):
        return "resolves into the git folder"
    return None


def _check_case(ctx: ApplyContext, rel: str) -> str | None:
    if not ctx.insensitive:
        return None
    cur = ctx.workspace
    for part in rel.split("/"):
        key = str(cur)
        names = ctx.listings.get(key)
        if names is None:
            names = ctx.listings[key] = os.listdir(cur) if cur.is_dir() else []
        if part not in names:
            clash = next((n for n in names if n.casefold() == part.casefold()), None)
            if clash:
                return f"differs only in letter case from the existing {clash}"
        cur = cur / part
    return None


def _check_existing(target: Path) -> str | None:
    if not os.path.lexists(target):
        return None
    if link_like(target):
        return "the host path is a symlink"
    if not target.is_file():
        return "the host path is not a plain file"
    return None


def check_target(ctx: ApplyContext, rel: str) -> str | None:
    """The reason the host path of ``rel`` must not be written or deleted; None when it may."""
    target = ctx.workspace / rel
    for step in (lambda: _check_parents(ctx.workspace, rel), lambda: _check_real_path(ctx, rel),
                 lambda: _check_case(ctx, rel), lambda: _check_existing(target)):
        problem = step()
        if problem:
            return problem
    return None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unchanged_since(path: Path, base: HostState | None) -> bool:
    """True when the host file is still what rex last loaded or wrote. Asked before a host file is overwritten or
    deleted, so the content decides: a change can keep the size and the time."""
    if base is None or not path.is_file():
        return False
    return path.stat().st_size == base.size and file_sha256(path) == base.sha256


def save_copy(root: Path, rel: str, staged: Path) -> Path:
    """Copy ``staged`` to ``root/rel``. A file in the way of a folder, or another content under the name, is left
    alone: that part of the path gets ``~2``, ``~3``, ... (the same content is saved once)."""
    dest, parts = root, rel.split("/")
    for number, part in enumerate(parts, 1):
        name, count = dest / part, 1
        while os.path.lexists(name) and not (name.is_dir() if number < len(parts)
                                             else name.is_file() and file_sha256(name) == file_sha256(staged)):
            count += 1
            name = dest / f"{part}~{count}"
        dest = name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, dest)
    return dest


def _save_aside(ctx: ApplyContext, rel: str, staged: Path | None) -> str:
    if staged is None:
        return "nothing to save"
    return f"container version saved at {save_copy(ctx.aside, rel, staged)}"


def _ensure_parents(workspace: Path, rel: str) -> None:
    cur = workspace
    for part in rel.split("/")[:-1]:
        cur = cur / part
        if not os.path.lexists(cur):
            cur.mkdir()


def write_atomic(target: Path, staged: Path, exec_bit: bool, budget: WaitBudget | None = None) -> None:
    """Copy ``staged`` next to ``target`` and ``os.replace`` it. POSIX: the mode of an existing file is kept (a new
    file gets 0o644) and its execute bits follow ``exec_bit``, the bit the container had."""
    tmp = target.with_name(f".{target.name}.rex-{os.getpid()}.tmp")
    try:
        shutil.copyfile(staged, tmp)
        if os.name == "posix":
            current = target.stat().st_mode & 0o777 if target.exists() else 0o644
            current = (current | 0o111) if exec_bit else (current & ~0o111)
            os.chmod(tmp, current)
        retry_locked(lambda: os.replace(tmp, target), budget, target)
    finally:
        tmp.unlink(missing_ok=True)


def _record(ctx: ApplyContext, rel: str) -> None:
    path = ctx.workspace / rel
    st = path.stat()
    ctx.baseline[rel] = HostState(st.st_size, st.st_mtime_ns, file_sha256(path))


def _apply_delete(ctx: ApplyContext, rel: str) -> str:
    target = ctx.workspace / rel
    if not os.path.lexists(target):
        ctx.baseline.pop(rel, None)
        return "identical"
    if not unchanged_since(target, ctx.baseline.get(rel)):
        return "conflict: the host file changed since the last sync, so it was not deleted"
    retry_locked(target.unlink, ctx.waits, target)
    ctx.baseline.pop(rel, None)
    return "applied"


def _apply_write(ctx: ApplyContext, e: Entry, staged: Path, exec_bit: bool) -> str:
    target = ctx.workspace / e.path
    exists = os.path.lexists(target)
    if exists and file_sha256(target) == (e.sha256 or file_sha256(staged)):
        _record(ctx, e.path)
        return "identical"
    base = ctx.baseline.get(e.path)
    if (exists or base is not None) and not unchanged_since(target, base):
        return "conflict: the host file changed since the last sync; " + _save_aside(ctx, e.path, staged)
    _ensure_parents(ctx.workspace, e.path)
    write_atomic(target, staged, exec_bit, ctx.waits)
    _record(ctx, e.path)
    return "applied"


def apply_change(ctx: ApplyContext, e: Entry, staged: Path | None, exec_bit: bool = False) -> str:
    """Apply one entry to the host. Returns ``applied``, ``identical``, ``refused: why``, ``conflict: ...`` or ``retry: ...``."""
    problem = check_target(ctx, e.path)
    try:
        if problem:  # e.g. the host turned a folder into a file: the edit is kept aside, it will not come again
            where = "" if staged is None else f"; {_save_aside(ctx, e.path, staged)}"
            return f"refused: {problem}{where}"
        if e.op == "del":
            return _apply_delete(ctx, e.path)
        if staged is None:
            return "refused: no staged content"
        return _apply_write(ctx, e, staged, exec_bit)
    except OSError as err:
        return f"retry: {err.__class__.__name__} while writing ({err.strerror or err})"
