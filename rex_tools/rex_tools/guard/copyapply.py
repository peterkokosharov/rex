# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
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
from dataclasses import dataclass, field
from pathlib import Path

from .changeset import Entry
from .copyin import HostState
from .copynames import has_git_component


@dataclass
class ApplyContext:
    """What one sync needs to know about the host."""

    workspace: Path
    baseline: dict[str, HostState]
    gitdirs: list[Path]
    aside: Path
    insensitive: bool = False
    listings: dict[str, list[str]] = field(default_factory=dict)


def host_is_case_insensitive(workspace: Path) -> bool:
    """True when the workspace path also exists with swapped letter case (Windows, macOS); never writes."""
    text = str(workspace)
    swapped = text.swapcase()
    if swapped != text:
        return os.path.exists(swapped)
    return sys.platform in ("win32", "darwin")


def _link_like(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _check_parents(workspace: Path, rel: str) -> str | None:
    cur = workspace
    for part in rel.split("/")[:-1]:
        cur = cur / part
        if not os.path.lexists(cur):
            return None  # the rest is created by us, one real folder at a time
        if _link_like(cur):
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
    if _link_like(target):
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
    """True when the host file is still what rex last loaded or wrote (stat first, then content)."""
    if base is None or not path.is_file():
        return False
    st = path.stat()
    if st.st_size == base.size and st.st_mtime_ns == base.mtime_ns:
        return True
    return st.st_size == base.size and file_sha256(path) == base.sha256


def _save_aside(ctx: ApplyContext, rel: str, staged: Path | None) -> str:
    if staged is None:
        return "nothing to save"
    dest = ctx.aside / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(staged, dest)
    return f"container version saved at {dest}"


def _ensure_parents(workspace: Path, rel: str) -> None:
    cur = workspace
    for part in rel.split("/")[:-1]:
        cur = cur / part
        if not os.path.lexists(cur):
            cur.mkdir()


def write_atomic(target: Path, staged: Path, exec_bit: bool) -> None:
    """Copy ``staged`` next to ``target`` and ``os.replace`` it. POSIX: the mode of an existing file is kept (a new
    file gets 0o644) and its execute bits follow ``exec_bit``, the bit the container had."""
    tmp = target.with_name(f".{target.name}.rex-{os.getpid()}.tmp")
    try:
        shutil.copyfile(staged, tmp)
        if os.name == "posix":
            current = target.stat().st_mode & 0o777 if target.exists() else 0o644
            current = (current | 0o111) if exec_bit else (current & ~0o111)
            os.chmod(tmp, current)
        os.replace(tmp, target)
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
    target.unlink()
    ctx.baseline.pop(rel, None)
    return "applied"


def _apply_write(ctx: ApplyContext, e: Entry, staged: Path, exec_bit: bool) -> str:
    target = ctx.workspace / e.path
    exists = os.path.lexists(target)
    if exists and file_sha256(target) == e.sha256:
        _record(ctx, e.path)
        return "identical"
    base = ctx.baseline.get(e.path)
    if (exists or base is not None) and not unchanged_since(target, base):
        return "conflict: the host file changed since the last sync; " + _save_aside(ctx, e.path, staged)
    _ensure_parents(ctx.workspace, e.path)
    write_atomic(target, staged, exec_bit)
    _record(ctx, e.path)
    return "applied"


def apply_change(ctx: ApplyContext, e: Entry, staged: Path | None, exec_bit: bool = False) -> str:
    """Apply one entry to the host. Returns ``applied``, ``identical``, ``refused: why`` or ``conflict: ...``."""
    problem = check_target(ctx, e.path)
    if problem:
        return f"refused: {problem}"
    try:
        if e.op == "del":
            return _apply_delete(ctx, e.path)
        if staged is None:
            return "refused: no staged content"
        return _apply_write(ctx, e, staged, exec_bit)
    except OSError as err:
        return f"refused: {err.__class__.__name__} while writing ({err.strerror or err})"
