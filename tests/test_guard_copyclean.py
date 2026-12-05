# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Clean-up of saved held/conflict copies of old copy sessions (guard/copyclean.py)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from ai_runtime_rex.core.guard.copyclean import prune_sessions

DAY = 86400.0


def _session(root: Path, name: str, age_days: float, now: float) -> Path:
    folder = root / name
    (folder / "held").mkdir(parents=True)
    saved = folder / "held" / "x.txt"
    saved.write_text("v")
    stamp = now - age_days * DAY
    for path in (saved, folder / "held", folder):
        os.utime(path, (stamp, stamp))
    return folder


def test_old_sessions_are_removed_and_recent_ones_kept(tmp_path):
    tmp_path = tmp_path / "sessions"
    now = time.time()
    old, fresh, own = (_session(tmp_path, n, a, now) for n, a in (("101", 9), ("102", 1), ("103", 0)))
    removed = prune_sessions(tmp_path, own, keep_sessions=10, keep_days=7, now=now, is_alive=lambda pid: False)
    assert removed == [old] and not old.exists() and fresh.exists() and own.exists()


def test_only_the_newest_n_sessions_are_kept(tmp_path):
    tmp_path = tmp_path / "sessions"
    now = time.time()
    own = _session(tmp_path, "1", 0, now)
    others = [_session(tmp_path, str(200 + i), i + 1, now) for i in range(4)]  # 1, 2, 3, 4 days old
    removed = prune_sessions(tmp_path, own, keep_sessions=3, keep_days=7, now=now, is_alive=lambda pid: False)
    assert sorted(removed) == sorted(others[2:])  # this session + the 2 newest others are kept
    assert others[0].exists() and others[1].exists() and own.exists()


def test_a_session_whose_process_is_alive_is_never_touched(tmp_path):
    tmp_path = tmp_path / "sessions"
    now = time.time()
    own = _session(tmp_path, "1", 0, now)
    running = _session(tmp_path, "300", 30, now)
    assert prune_sessions(tmp_path, own, 1, 7, now=now, is_alive=lambda pid: pid == 300) == []
    assert running.exists()


def test_a_missing_root_and_stray_files_are_harmless(tmp_path):
    tmp_path = tmp_path / "sessions"
    tmp_path.mkdir()
    assert prune_sessions(tmp_path / "nothing", tmp_path / "nothing" / "1", 10, 7) == []
    (tmp_path / "stray.txt").write_text("x")
    assert prune_sessions(tmp_path, tmp_path / "1", 10, 7, is_alive=lambda pid: False) == []
    assert (tmp_path / "stray.txt").exists()
