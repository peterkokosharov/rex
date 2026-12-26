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
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from .changeset import parse_entries
from .copyin import HostState, plan_copy, write_copy_tar
from .copyvol import CopyError, fill_volume

_SECOND = 1_000_000_000
_UNKNOWN = HostState(-1, -1, "")  # the copy may hold anything here: no host file ever matches it


def _differs(path: Path, base: HostState | None) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return base is None or (st.st_size, st.st_mtime_ns) != (base.size, base.mtime_ns)


def _remove(engine: str, container: str, names: list[str], timeout: float) -> None:
    try:
        done = subprocess.run([engine, "exec", "-i", "-w", "/workspace", container, "xargs", "-0", "rm", "-f", "--"],
                              input=b"\0".join(n.encode("utf-8") for n in names), capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise CopyError(f"cannot remove deleted files from the copy: {e}") from None
    if done.returncode != 0:
        raise CopyError(f"cannot remove deleted files from the copy: {done.stderr.decode('utf-8', 'replace')[:200]}")


def pull(session: Any, client: Any, touched: set[str]) -> list[str]:
    """Bring host-only changes into the copy; the names. ``touched``: what the container changed. Raises CopyError."""
    ws, base = session.workspace, session.baseline
    plan = plan_copy(ws, session.settings)
    plan.files = [n for n in plan.files if n not in touched and _differs(ws / n, base.get(n))]
    gone = [n for n in base if n not in touched and not os.path.lexists(ws / n)]
    names = [*plan.files, *gone]
    if not names:
        return []
    before = {n: base.get(n) for n in plan.files}
    base.update(dict.fromkeys(names, _UNKNOWN))  # before the first write: whatever breaks, the host is safe
    fresh: dict[str, HostState] = {}
    try:
        _push(session, client, plan, gone, fresh)
        acks = [{"path": n, "op": "mod", "kind": "f", "size": s.size, "sha256": s.sha256,
                 "mtime_ns": s.mtime_ns // _SECOND * _SECOND} for n, s in fresh.items()]
        client.ws_ack(acks + [{"path": n, "op": "del"} for n in gone])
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


def _push(session: Any, client: Any, plan: Any, gone: list[str], fresh: dict[str, HostState]) -> None:
    ws, limit = session.workspace, session.settings.timeout
    if plan.files:
        fill_volume(session.engine, session.image, session.volume,
                    lambda stream: write_copy_tar(ws, plan, stream, fresh, limit), limit)
    if gone:
        _remove(session.engine, client.container_name, gone, limit)


def _settle(client: Any, names: list[str]) -> None:
    """After a broken push: what lies at its paths now is ours, so tell the container's manifest. Best effort: without
    it the next sync lists these paths and ``_UNKNOWN`` turns a difference into a conflict."""
    ours = set(names)
    try:
        landed = [e.as_ack() for e in parse_entries(client.ws_changes(0)) if e.path in ours]
        if landed:
            client.ws_ack(landed)
    except Exception:  # NOSONAR the first error is the one to report
        pass
