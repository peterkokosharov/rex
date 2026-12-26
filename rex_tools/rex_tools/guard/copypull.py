# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""Host to copy (0.5.2): files that changed on the host during the session go into the guard volume.

Part of every sync, after the container's own changes were handled. A path the container changed in this sync is never
touched, so no work of the agent is overwritten; the copy-in rules decide what may enter (ignored files, links and git
folders stay out). Each file is acknowledged with the values it has in the volume, so it does not come back as a change.

A push that breaks half way (0.5.5: tar error, time limit, Ctrl+C, a dead guard) must never be taken for the agent's
work. Before the first write every path of the push gets the baseline ``_UNKNOWN``: the host is then not written from
the copy at such a path without a conflict, and the next sync pushes it again. After a failure what did land is also
acknowledged at once, so it is not even reported.

Removals come first (0.5.5): a file the host replaced by a folder, or a folder by a file, would block the extract, and
a link the agent left in the copy would carry a removal or the extract to another folder. So every link or non-folder
above any path of the push goes first. A folder is only cleared away when the sync has dealt with everything the agent
had in it.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Any

from .changeset import parse_entries
from .copyin import HostState, linked_parent, plan_copy, write_copy_tar
from .copyvol import CopyError, fill_volume

_SECOND = 1_000_000_000
_UNKNOWN = HostState(-1, -1, "")  # the copy may hold anything here: no host file ever matches it


# One argument per step, the first letter says which, in this order: f folder above a path (a link or anything else that
# is no folder goes), g gone file, e folder left empty, d file to be written (a link or folder of that name goes).
_REMOVE = """for a; do p=${a#?}; case $a in
f*) if [ -L "$p" ] || { [ -e "$p" ] && [ ! -d "$p" ]; }; then rm -f -- "$p" || exit 1; fi;;
g*) rm -f -- "$p" || exit 1;;
e*) rmdir -- "$p" 2>/dev/null || true;;
d*) if [ -L "$p" ]; then rm -f -- "$p" || exit 1; elif [ -d "$p" ]; then rm -rf -- "$p" || exit 1; fi;;
esac; done"""


def _remove(engine: str, container: str, steps: list[str], timeout: float) -> None:
    command = [engine, "exec", "-i", "-w", "/workspace", container, "xargs", "-0", "sh", "-c", _REMOVE, "sh"]
    try:
        done = subprocess.run(command, input=b"".join(a.encode("utf-8") + b"\0" for a in steps), capture_output=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise CopyError(f"cannot remove deleted files from the copy: {e}") from None
    if done.returncode != 0:
        raise CopyError(f"cannot remove deleted files from the copy: {done.stderr.decode('utf-8', 'replace')[:200]}")


def _parents(name: str) -> list[str]:
    """``a`` and ``a/b`` for ``a/b/c``."""
    parts = name.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _left(ws: Path, name: str, linked: dict[str, bool]) -> bool:
    """The host has no plain file of this workspace here any more (a path that cannot be checked counts as there)."""
    try:
        return linked_parent(ws, name, linked) or not stat.S_ISREG(os.lstat(ws / name).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False


def _free(names: Any, touched: set[str]) -> list[str]:
    """The names the agent did not change, with nothing changed in them and no file of its in their place."""
    above = {p for t in touched for p in _parents(t)}
    return [n for n in names if n not in touched and n not in above and touched.isdisjoint(_parents(n))]


def _steps(ws: Path, files: list[str], gone: list[str]) -> list[str]:
    above = sorted({p for n in (*files, *gone) for p in _parents(n)}, key=len)  # outermost first
    emptied = {p for n in gone for p in _parents(n) if not os.path.isdir(ws / p)}
    return [*(f"f{p}" for p in above), *(f"g{n}" for n in gone),
            *(f"e{p}" for p in sorted(emptied, key=len, reverse=True)), *(f"d{n}" for n in files)]


def pull(session: Any, client: Any, touched: set[str]) -> list[str]:
    """Bring host-only changes into the copy; the names. ``touched``: what the container changed. Raises CopyError."""
    ws, base = session.workspace, session.baseline
    plan = plan_copy(ws, session.settings, known=base)
    plan.files = _free(plan.files, touched)
    linked: dict[str, bool] = {}
    gone = [n for n in _free(base, touched) if _left(ws, n, linked)]
    if not plan.files and not gone:
        return []
    late = {e.path for e in parse_entries(client.ws_changes(0))}  # listed again, right before anything is removed
    plan.files, gone = _free(plan.files, late), _free(gone, late)
    names = [*plan.files, *gone]
    if not names:
        return []
    before = {n: base.get(n) for n in plan.files}
    base.update(dict.fromkeys(names, _UNKNOWN))  # before the first write: whatever breaks, the host is safe
    fresh: dict[str, HostState] = {}
    try:
        _push(session, client, plan, _steps(ws, plan.files, gone), fresh)
        acks = [{"path": n, "op": "mod", "kind": "f", "size": s.size, "sha256": s.sha256,
                 "mtime_ns": s.mtime_ns // _SECOND * _SECOND} for n, s in fresh.items()]
        dels = {*gone, *(p for n in names for p in _parents(n))}  # a link removed above a path is gone too
        client.ws_ack([{"path": n, "op": "del"} for n in sorted(dels)] + acks)  # first: ``acks`` wins
    except BaseException:
        _settle(client, names)
        raise
    base.update(fresh)
    for name in gone:
        base.pop(name)
    for name in set(plan.files) - set(fresh):  # unreadable: not sent, the copy still has what it had
        old = before[name]
        if old is None:
            base.pop(name)
        else:
            base[name] = old
    return sorted([*fresh, *(f"{n} (deleted)" for n in gone)])


def _push(session: Any, client: Any, plan: Any, steps: list[str], fresh: dict[str, HostState]) -> None:
    ws, limit = session.workspace, session.settings.timeout
    if steps:
        _remove(session.engine, client.container_name, steps, limit)
    if plan.files:
        fill_volume(session.engine, session.image, session.volume,
                    lambda stream: write_copy_tar(ws, plan, stream, fresh, limit), limit)


def _settle(client: Any, names: list[str]) -> None:
    """After a broken push: what lies at its paths now is ours, so tell the container's manifest. Best effort: without
    it the next sync lists these paths and ``_UNKNOWN`` turns a difference into a conflict."""
    ours, above = set(names), {p for n in names for p in _parents(n)}  # ``above``: where we removed a link
    try:
        landed = [e.as_ack() for e in parse_entries(client.ws_changes(0))
                  if e.path in ours or (e.op == "del" and e.path in above)]
        if landed:
            client.ws_ack(landed)
    except Exception:  # NOSONAR the first error is the one to report
        pass
