# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-6
# Licensed under MIT License

"""Host to copy (0.5.2): files that changed on the host during the session go into the guard volume.

Part of every sync, after the container's own changes were handled. A path the container changed in this sync is never
touched, so no work of the agent is overwritten; the copy-in rules decide what may enter (ignored files, links and git
folders stay out). Each file is acknowledged with the values it has in the volume, so it does not come back as a change.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from .copyin import HostState, plan_copy, write_copy_tar
from .copyvol import CopyError, fill_volume

_SECOND = 1_000_000_000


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
    fresh: dict[str, HostState] = {}
    if plan.files:
        limit = session.settings.timeout
        fill_volume(session.engine, session.image, session.volume,
                    lambda stream: write_copy_tar(ws, plan, stream, fresh, limit), limit)
    if gone:
        _remove(session.engine, client.container_name, gone, session.settings.timeout)
    acks = [{"path": n, "op": "mod", "kind": "f", "size": s.size, "sha256": s.sha256,
             "mtime_ns": s.mtime_ns // _SECOND * _SECOND} for n, s in fresh.items()]
    acks += [{"path": n, "op": "del"} for n in gone]
    if acks:
        client.ws_ack(acks)
    base.update(fresh)
    for name in gone:
        base.pop(name)
    return sorted([*fresh, *(f"{n} (deleted)" for n in gone)])
