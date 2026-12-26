# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""What cannot be written to the host is not lost at the end of the session, waiting for a held file is bounded, a saved
copy never blocks or overwrites another one, and the link check looks at each folder once (0.5.5)."""

from __future__ import annotations

import os
import shutil
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from rex_tools.guard import copyapply, copyin, sync as syncmod
from rex_tools.guard.copyin import CopySettings, plan_copy

from test_guard_copypull import pair  # noqa: F401  (the fixture)


def conflicts(tmp_path):
    root = tmp_path / "state/conflicts"
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


def held_by_another(monkeypatch):
    def locked(src, dst):
        raise PermissionError(13, "held by another program")

    sleeps = []
    monkeypatch.setattr(copyapply.os, "replace", locked)
    monkeypatch.setattr(copyapply, "time", SimpleNamespace(sleep=sleeps.append))  # that module's sleeps only
    monkeypatch.setattr(copyapply, "_ON_WINDOWS", True)
    return sleeps


def test_the_last_sync_saves_what_it_cannot_write(pair, tmp_path, monkeypatch):  # noqa: F811
    session, client, ws, vol = pair
    client.stop = lambda: None
    monkeypatch.setattr(syncmod, "remove_volume", lambda *a: True)
    (vol / "a.txt").write_text("agent work\n")
    held_by_another(monkeypatch)
    assert "retry at the next sync" in session.sync(client).format() and not conflicts(tmp_path)
    text = session.close(client).format()
    assert conflicts(tmp_path) == {"a.txt": "agent work\n"} and session.saved_paths()
    assert "next sync" not in text and "NOT written" in text and "saved at" in text
    assert (ws / "a.txt").read_text() == "a.txt one\n"


@pytest.mark.parametrize("read_only, most", [(False, 1.0), (True, 0)])
def test_waiting_for_held_files_is_bounded_per_sync(pair, monkeypatch, read_only, most):  # noqa: F811
    session, client, ws, vol = pair
    names = [f"r{i}" for i in range(30)]
    for n in names:
        (ws / n).write_text("user\n")
    session.sync(client)
    for n in names:
        (vol / n).write_text("agent\n")
        if read_only:
            os.chmod(ws / n, stat.S_IREAD)
    sleeps = held_by_another(monkeypatch)
    done = threading.Event()

    def another_thread():  # e.g. one left over from an earlier test: its sleeps are not the sync's
        while not done.is_set():
            time.sleep(0.001)

    other = threading.Thread(target=another_thread, daemon=True)
    other.start()
    try:
        for _ in range(2):  # the budget is per sync, not per session
            sleeps.clear()
            assert len(session.sync(client).retry) == 30
            assert sum(sleeps) <= most and bool(sleeps) is not read_only
    finally:
        done.set()
        other.join(5)
        for n in names:
            os.chmod(ws / n, stat.S_IREAD | stat.S_IWRITE)


def test_a_saved_copy_neither_blocks_nor_overwrites_another(pair, tmp_path):  # noqa: F811
    session, client, ws, vol = pair

    def turn(agent_path, text, host):
        (vol / agent_path).write_text(text)
        host()
        assert not session.sync(client).retry
        session.sync(client)

    def file_to_folder():
        (ws / "a.txt").unlink()
        (ws / "a.txt").mkdir()
        (ws / "a.txt/y").write_text("y\n")

    def folder_to_file():
        shutil.rmtree(ws / "a.txt")
        (ws / "a.txt").write_text("file again\n")

    turn("a.txt", "AGENT 1\n", file_to_folder)
    turn("a.txt/y", "AGENT 2\n", folder_to_file)
    turn("a.txt", "AGENT 3\n", file_to_folder)
    assert sorted(conflicts(tmp_path).values()) == ["AGENT 1\n", "AGENT 2\n", "AGENT 3\n"]


def test_a_held_file_listed_again_is_saved_once(pair, tmp_path):  # noqa: F811
    session, client, ws, vol = pair
    (vol / "Makefile").write_text("all:\n")
    for _ in range(3):
        assert session.sync(client).held
    assert [p.name for p in (tmp_path / "state/held").iterdir()] == ["Makefile"]


def test_the_link_check_looks_at_each_folder_once(tmp_path, monkeypatch):
    (tmp_path / "p/q").mkdir(parents=True)
    for i in range(50):
        (tmp_path / f"p/q/f{i}").write_text("x")
    looked, real = [], copyin.link_like
    monkeypatch.setattr(copyin, "link_like", lambda path: looked.append(path) or real(path))
    assert len(plan_copy(tmp_path, CopySettings()).files) == 50
    assert len(looked) == 2
