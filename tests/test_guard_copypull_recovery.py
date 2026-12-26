# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""A push of host changes into the guard copy that breaks half way (tar error, timeout, a failed removal or
acknowledgement, Ctrl+C): what did land is never taken for the agent's work at a later sync."""

from __future__ import annotations

import tarfile

import pytest

from rex_tools.guard import copypull
from rex_tools.guard.copyvol import CopyError

from test_guard_copypull import pair  # noqa: F401  (the fixture)


def partial_fill(vol, error):
    """``tar -x`` that extracts everything, cuts the last file short and then fails."""
    def fill(engine, image, volume, write_tar, timeout):
        archive = vol.parent / "broken.tar"
        with open(archive, "wb") as f:
            write_tar(f)
        with tarfile.open(archive) as tar:
            members = tar.getmembers()
            tar.extractall(vol, filter="data")
        (vol / members[-1].name).write_bytes(b"cut")
        raise error
    return fill


def host_edits(ws):
    (ws / "b.txt").write_text("host version of b, longer\n")
    (ws / "n.txt").write_text("a new file\n")
    (ws / "z.txt").write_text("another new file, cut short by the failure\n")


def the_user_takes_it_back(ws):
    (ws / "n.txt").unlink()
    (ws / "z.txt").unlink()
    (ws / "b.txt").write_text("b.txt one\n")


def assert_the_host_stays(session, client, ws, vol):
    for _ in range(3):
        report = session.sync(client, approve=lambda *a: True)
        assert not report.applied and not report.conflicts, report.format()
        assert not (ws / "n.txt").exists() and not (ws / "z.txt").exists()
        assert (ws / "b.txt").read_text() == "b.txt one\n"
    assert not (vol / "n.txt").exists() and not (vol / "z.txt").exists()
    assert (vol / "b.txt").read_text() == "b.txt one\n" and client.ws_changes(1 << 20) == []


@pytest.mark.parametrize("error", [CopyError("tar: exit 2"), CopyError("killed after the time limit")])
def test_a_partly_extracted_push_never_undoes_the_users_work(pair, monkeypatch, error):  # noqa: F811
    session, client, ws, vol = pair
    real = copypull.fill_volume
    host_edits(ws)
    monkeypatch.setattr(copypull, "fill_volume", partial_fill(vol, error))
    assert str(error) in session.sync(client).notes[0]
    monkeypatch.setattr(copypull, "fill_volume", real)
    the_user_takes_it_back(ws)
    assert_the_host_stays(session, client, ws, vol)


def test_a_failed_removal_after_the_extract(pair, monkeypatch):  # noqa: F811
    session, client, ws, vol = pair
    real = copypull._remove

    def broken(*a):
        raise CopyError("cannot remove")

    host_edits(ws)
    (ws / "d.txt").unlink()
    monkeypatch.setattr(copypull, "_remove", broken)
    assert "cannot remove" in session.sync(client).notes[0]
    monkeypatch.setattr(copypull, "_remove", real)
    the_user_takes_it_back(ws)
    assert_the_host_stays(session, client, ws, vol)
    assert not (ws / "d.txt").exists() and not (vol / "d.txt").exists()


@pytest.mark.parametrize("error", [RuntimeError("guard gone"), KeyboardInterrupt()])
def test_nothing_acknowledged_because_the_guard_is_gone_or_ctrl_c(pair, monkeypatch, error):  # noqa: F811
    session, client, ws, vol = pair
    real = client.ws_ack

    def broken(entries):
        raise error

    host_edits(ws)
    client.ws_ack = broken
    if isinstance(error, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            session.sync(client)
    else:
        assert "guard gone" in session.sync(client).notes[0]
    client.ws_ack = real
    the_user_takes_it_back(ws)
    for _ in range(3):
        report = session.sync(client, approve=lambda *a: True)
        assert not report.applied, report.format()  # a conflict may be reported; nothing reaches the host
        assert not (ws / "n.txt").exists() and not (ws / "z.txt").exists()
        assert (ws / "b.txt").read_text() == "b.txt one\n"
    assert (vol / "b.txt").read_text() == "b.txt one\n" and client.ws_changes(1 << 20) == []
