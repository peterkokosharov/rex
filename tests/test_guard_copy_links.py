# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""Links never carry a sync somewhere else: a link the agent left in the guard copy is not followed by the removals or
the extract, and a linked folder on the host does not bring other files into the copy (0.5.5).

On Linux and macOS these are real symlinks. On Windows, where a symlink needs a right that a normal user lacks, they are
directory junctions (Git Bash's sh sees a junction as a link) and the container-side scan is told to see them as such."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

from guard import wsstate
from rex_tools.guard.copyin import CopySettings, plan_copy

from test_guard_copypull import pair  # noqa: F401  (the fixture)

YES = lambda *a: True  # noqa: E731


def link(target, path):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
    else:
        os.symlink(target, path, target_is_directory=True)


@pytest.fixture(autouse=True)
def junctions_are_links(monkeypatch):
    if os.name != "nt":
        return
    monkeypatch.setattr(pathlib.Path, "is_symlink", lambda self: os.path.islink(self) or os.path.isjunction(self))
    real = wsstate._scan_entry
    monkeypatch.setattr(wsstate, "_scan_entry", lambda path, rel, found, force="":
                        real(path, rel, found, "l" if os.path.isjunction(path) else force))


def folders(ws, **files):
    for name, text in files.items():
        path = ws / name.replace("_", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def settle(session, client, times=4):
    for _ in range(times):
        report = session.sync(client, approve=YES)
        assert not report.notes, report.format()


def test_a_new_host_file_below_an_agent_link_empties_nothing(pair):  # noqa: F811
    session, client, ws, vol = pair
    folders(ws, v2_x_keep="USER\n")
    settle(session, client, 1)
    link(vol / "v2", vol / "current")
    settle(session, client, 1)
    folders(ws, current_x="new\n")
    settle(session, client)
    assert (ws / "v2/x/keep").read_text() == "USER\n" and (vol / "v2/x/keep").read_text() == "USER\n"
    assert (vol / "current/x").read_text() == "new\n" and not os.path.isjunction(vol / "current")


@pytest.mark.parametrize("change", ["edit", "delete"])
def test_a_host_change_below_an_agent_link_stays_where_it_is(pair, change):  # noqa: F811
    session, client, ws, vol = pair
    folders(ws, a_w="a user\n", b_w="b user\n")
    settle(session, client, 1)
    shutil.rmtree(vol / "a")
    link(vol / "b", vol / "a")
    client.ws_ack(client.ws_changes(1 << 20))  # the sync has dealt with the link; the baseline still has a/w
    if change == "edit":
        (ws / "a/w").write_text("a edited by the user\n")
    else:
        (ws / "a/w").unlink()
    settle(session, client)
    assert (ws / "b/w").read_text() == "b user\n" and (vol / "b/w").read_text() == "b user\n"


@pytest.mark.parametrize("in_git", [False, True])
def test_a_linked_folder_on_the_host_brings_nothing_into_the_copy(tmp_path, in_git):
    ws, outside = tmp_path / "ws", tmp_path / "outside"
    folders(ws, d_f="inside\n")
    folders(outside, f="NOT OF THIS WORKSPACE\n")
    if in_git:  # the index still lists d/f after d became a link
        subprocess.run(["git", "init", "-q", str(ws)], check=True)
        subprocess.run(["git", "-C", str(ws), "add", "d/f"], check=True)
    shutil.rmtree(ws / "d")
    link(outside, ws / "d")
    assert plan_copy(ws, CopySettings()).files == []


def test_a_folder_the_host_turned_into_a_link_leaves_the_copy(pair):  # noqa: F811
    session, client, ws, vol = pair
    folders(ws, d_w="d\n", e_w="e\n")
    settle(session, client, 1)
    shutil.rmtree(ws / "d")
    link(ws / "e", ws / "d")
    settle(session, client)
    assert not (vol / "d/w").exists() and (ws / "e/w").read_text() == "e\n" and (vol / "e/w").exists()


def test_a_push_that_fails_after_removing_a_link_reports_nothing_as_the_agents(pair, monkeypatch):  # noqa: F811
    from rex_tools.guard import copypull

    session, client, ws, vol = pair
    folders(ws, v2_x="x\n")
    settle(session, client, 1)
    link(vol / "v2", vol / "current")
    settle(session, client, 1)
    folders(ws, current_x="new\n")

    def broken(*a, **kw):
        raise RuntimeError("tar failed")

    with monkeypatch.context() as patch:
        patch.setattr(copypull, "fill_volume", broken)
        session.sync(client)
    report = session.sync(client, approve=YES)
    assert not report.refused and not report.notes and not report.applied, report.format()
    assert (ws / "current/x").read_text() == "new\n" and (vol / "current/x").read_text() == "new\n"


@pytest.mark.skipif(os.name == "nt", reason="needs a real file symlink; Windows has no right to make one as a user")
def test_a_file_link_the_agent_left_is_replaced_not_written_through(pair):  # noqa: F811
    session, client, ws, vol = pair
    folders(ws, a="a user\n", b="b user\n")
    settle(session, client, 1)
    (vol / "a").unlink()
    os.symlink("b", vol / "a")
    client.ws_ack(client.ws_changes(1 << 20))
    (ws / "a").write_text("a edited by the user\n")
    settle(session, client)
    assert (ws / "b").read_text() == "b user\n" and (vol / "b").read_text() == "b user\n"
    assert (vol / "a").read_text() == "a edited by the user\n" and not (vol / "a").is_symlink()
