# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""A file above ``sync_max_file_bytes`` leaves the copy (0.5.5): the REAL fetch with the real tar, only ``engine exec``
is replaced by a local shell in the volume folder."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace

import pytest

from rex_tools.guard import changeset, sync as syncmod

REAL_FETCH = changeset.fetch_files

from test_guard_copypull import pair  # noqa: E402,F401  (the fixture)

BIG = "AGENT" * 10


@pytest.fixture
def real(pair, monkeypatch):  # noqa: F811
    session, client, ws, vol = pair
    where = str(vol)
    if shutil.which("cygpath"):
        where = subprocess.run(["cygpath", "-u", where], capture_output=True, text=True, check=True).stdout.strip()
    monkeypatch.setattr(syncmod, "fetch_files", REAL_FETCH)
    monkeypatch.setattr(changeset, "_fetch_command", lambda engine, name: [
        shutil.which("sh"), "-c", f"cd '{where}' && exec tar -c -f - --null --no-recursion -T -"])
    client.stop = lambda: None
    monkeypatch.setattr(syncmod, "remove_volume", lambda engine, name: True)
    session.settings = replace(session.settings, sync_max_file_bytes=10)
    (vol / "big.csv").write_text(BIG)
    return session, client, ws


def test_an_approved_big_file_lands_once(real):
    session, client, ws = real
    report = session.sync(client, lambda *a: True)
    assert report.applied == ["big.csv"] and not report.retry and (ws / "big.csv").read_text() == BIG
    assert session.sync(client, lambda *a: True).empty


def test_an_unapproved_big_file_is_saved_at_the_end(real, tmp_path):
    session, client, ws = real
    session.close(client)
    assert (tmp_path / "state/held/big.csv").read_text() == BIG and not (ws / "big.csv").exists()


def test_what_is_above_sync_max_bytes_stays_in_the_kept_volume(real, tmp_path, capsys):
    session, client, ws = real
    session.settings = replace(session.settings, sync_max_bytes=20)
    session.close(client)
    assert not (tmp_path / "state/held/big.csv").exists() and (tmp_path / "kept" / session.volume).exists()
    assert "is KEPT" in capsys.readouterr().err
