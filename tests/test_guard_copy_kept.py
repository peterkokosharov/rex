# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""The end of a session: what is not applied is saved under ``held/``; while anything is unsaved the volume is kept,
left alone by the start-up sweep and named to the user (0.5.5)."""

from __future__ import annotations

import subprocess
from dataclasses import replace

import pytest

from rex_tools.guard import copyvol, sync as syncmod
from rex_tools.guard.changeset import Fetched

from test_guard_copypull import pair  # noqa: F401  (the fixture)


@pytest.fixture
def ending(pair, monkeypatch, tmp_path, capsys):  # noqa: F811
    session, client, ws, vol = pair
    removed = []
    client.stop = lambda: None
    monkeypatch.setattr(syncmod, "remove_volume", lambda engine, name: removed.append(name) or True)

    def end():
        report = session.close(client)
        held = tmp_path / "state/held"
        saved = {p.relative_to(held).as_posix(): p.read_text() for p in held.rglob("*") if p.is_file()}
        return (report.format() if report else ""), saved, capsys.readouterr().err

    return session, client, ws, vol, removed, end


def test_an_unapproved_bulk_change_is_saved_not_dropped(ending):
    session, client, ws, vol, removed, end = ending
    for i in range(60):
        (ws / f"f{i}").write_text("u")
    session.sync(client)
    for i in range(60):
        (vol / f"f{i}").unlink()
    (vol / "result.py").write_text("AGENT\n")
    text, saved, _ = end()
    assert saved["result.py"] == "AGENT\n" and len(saved["DELETIONS-NOT-APPLIED.txt"].split()) == 60
    assert "nothing of this sync was applied" in text and "needs your yes" not in text
    assert not (ws / "result.py").exists() and (ws / "f0").exists() and removed


def test_an_unapproved_big_file_and_a_read_only_change_are_saved(ending):
    session, client, ws, vol, removed, end = ending
    session.settings = replace(session.settings, sync_max_file_bytes=10, read_only=("a.txt",))
    (vol / "big.csv").write_text("AGENT" * 10)
    (vol / "a.txt").write_text("AGENT\n")
    text, saved, _ = end()
    assert saved == {"big.csv": "AGENT" * 10, "a.txt": "AGENT\n"} and "saved" in text and removed
    assert not (ws / "big.csv").exists() and (ws / "a.txt").read_text() == "a.txt one\n"


