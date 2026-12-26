# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Clean-up of the saved held and conflicting container versions of old copy sessions.

Each session keeps them under ``<state home>/copy-sessions/<pid>/``. At the start of a session the folders of other,
finished sessions are removed when they are older than ``copy_keep_days`` or not among the newest
``copy_keep_sessions``. The folder of a session whose process is still alive is never touched.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Callable

from .copyvol import pid_alive

_DAY = 86400.0


def _newest_mtime(folder: Path) -> float:
    """The newest modification time inside ``folder`` (or of the folder itself when it is empty)."""
    newest = folder.stat().st_mtime
    for path in folder.rglob("*"):
        try:
            newest = max(newest, path.lstat().st_mtime)
        except OSError:
            continue
    return newest


def prune_sessions(root: Path, own: Path, keep_sessions: int, keep_days: int, now: float | None = None,
                   is_alive: Callable[[int], bool] = pid_alive) -> list[Path]:
    """Remove old session folders under ``root``; returns the removed ones. Never raises for one stubborn folder."""
    now = time.time() if now is None else now
    found: list[tuple[float, Path]] = []
    try:
        children = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and p != own]
    except OSError:
        return []
    for folder in children:
        if folder.name == "kept" or folder.name.isdigit() and is_alive(int(folder.name)):  # kept: the marks of copyend
            continue
        try:
            found.append((_newest_mtime(folder), folder))
        except OSError:
            continue
    found.sort(key=lambda item: item[0], reverse=True)  # newest first
    removed: list[Path] = []
    for rank, (stamp, folder) in enumerate(found):
        if rank >= max(keep_sessions - 1, 0) or now - stamp > keep_days * _DAY:  # this session counts as one
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                removed.append(folder)
    return removed
