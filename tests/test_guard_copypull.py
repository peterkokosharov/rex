# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-6, claude-sonnet-5-6
"""Host changes enter the guard copy at a sync (0.5.2). The volume is a real folder read by the real container-side
change list (``guard/wsstate.py``); only the container engine is replaced (``engine exec`` runs in the volume folder)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from guard import wsstate
from rex_tools.guard import copypull, sync as syncmod
from rex_tools.guard.changeset import Fetched
from rex_tools.guard.copyin import CopySettings, plan_copy, write_copy_tar
from rex_tools.guard.copyvol import CopyError
from rex_tools.guard.sync import CopySession


class Client:
    container_name = "ctr"

    def __init__(self, vol, state):
        self.state = wsstate._CopyState(vol, state)
        self.state.ensure_snapshot()

    def ws_changes(self, limit):
        return self.state.changes(limit)

    def ws_ack(self, entries):
        self.state.ack(entries)


@pytest.fixture
def pair(tmp_path, monkeypatch):
    if not (shutil.which("xargs") and shutil.which("sh")):
        pytest.skip("needs sh and xargs (on Windows: Git Bash)")
    ws, vol = tmp_path / "ws", tmp_path / "vol"
    ws.mkdir()
    vol.mkdir()
    for n in ("a.txt", "b.txt", "d.txt"):
        (ws / n).write_text(n + " one\n")

    def fill(engine, image, volume, write_tar, timeout):
        archive = tmp_path / "x.tar"
        with open(archive, "wb") as f:
            write_tar(f)
        with tarfile.open(archive) as tar:
            tar.extractall(vol, filter="data")

    def fetch(engine, container, entries, staging, timeout):
        out = Fetched()
        for i, e in enumerate(entries):
            out.staged[e.path] = staging / f"f{i}"
            out.staged[e.path].write_bytes((vol / e.path).read_bytes())
        return out

    def exec_in_volume(argv, **kwargs):  # engine exec -i -w /workspace ctr PROGRAM ARGS
        assert argv[1:6] == ["exec", "-i", "-w", "/workspace", "ctr"]
        return subprocess.run([shutil.which(argv[6]), *argv[7:]], cwd=vol, **kwargs)

    monkeypatch.setattr(copypull, "fill_volume", fill)
    monkeypatch.setattr(copypull, "subprocess", SimpleNamespace(run=exec_in_volume,
                                                                SubprocessError=subprocess.SubprocessError))
    monkeypatch.setattr(syncmod, "fetch_files", fetch)
    session = CopySession("eng", ws, CopySettings(), tmp_path / "state")
    fill("", "", "", lambda s: write_copy_tar(ws, plan_copy(ws, session.settings), s, session.baseline, 60), 60)
    return session, Client(vol, tmp_path / "manifest"), ws, vol


def test_host_changes_reach_the_copy_once(pair):
    session, client, ws, vol = pair
    assert session.sync(client).empty
    (ws / "a.txt").write_text("a.txt two, longer\n")
    (ws / "sub").mkdir()
    (ws / "sub/new.txt").write_text("new\n")
    (ws / "d.txt").unlink()
    rep = session.sync(client)
    assert rep.pulled == ["a.txt", "d.txt (deleted)", "sub/new.txt"] and not rep.applied
    assert (vol / "a.txt").read_text() == "a.txt two, longer\n" and (vol / "sub/new.txt").exists()
    assert not (vol / "d.txt").exists() and "taken from the host" in rep.format()
    assert client.ws_changes(1 << 20) == [] and session.sync(client).empty  # nothing bounces back


def test_the_agent_can_edit_a_pulled_file_without_a_conflict(pair):
    session, client, ws, vol = pair
    (ws / "a.txt").write_text("host version\n")
    session.sync(client)
    (vol / "a.txt").write_text("agent version, longer\n")
    rep = session.sync(client)
    assert rep.applied == ["a.txt"] and not rep.conflicts and not rep.pulled
    assert (ws / "a.txt").read_text() == "agent version, longer\n"


def test_work_of_the_agent_is_never_overwritten(pair, tmp_path):
    session, client, ws, vol = pair
    (vol / "b.txt").write_text("agent edit of b\n")
    (ws / "a.txt").write_text("host edit of a\n")
    rep = session.sync(client)
    assert rep.applied == ["b.txt"] and rep.pulled == ["a.txt"]
    assert (ws / "b.txt").read_text() == (vol / "b.txt").read_text() == "agent edit of b\n"

    (vol / "b.txt").write_text("agent, second edit\n")  # both sides change the same file
    (ws / "b.txt").write_text("host edit of b, other\n")
    rep = session.sync(client)
    assert [c[0] for c in rep.conflicts] == ["b.txt"] and rep.pulled == []
    assert (vol / "b.txt").read_text() == "agent, second edit\n"
    assert (tmp_path / "state/conflicts/b.txt").read_text() == "agent, second edit\n"
    assert session.sync(client).pulled == ["b.txt"]  # saved aside, so the copy follows the kept host file


def test_a_held_file_keeps_the_agents_version_in_the_copy(pair):
    session, client, ws, vol = pair
    (vol / "Makefile").write_text("agent:\n")
    (ws / "Makefile").write_text("host:\n")
    for _ in range(2):
        rep = session.sync(client)
        assert [h[0] for h in rep.held] == ["Makefile"] and rep.pulled == []
    assert (vol / "Makefile").read_text() == "agent:\n" and (ws / "Makefile").read_text() == "host:\n"


def test_a_failed_pull_is_a_note_and_is_tried_again(pair, monkeypatch):
    session, client, ws, vol = pair
    real = copypull.fill_volume

    def broken(*a):
        raise CopyError("engine down")

    (vol / "b.txt").write_text("agent edit of b\n")
    (ws / "a.txt").write_text("host edit\n")
    monkeypatch.setattr(copypull, "fill_volume", broken)
    rep = session.sync(client)
    assert rep.applied == ["b.txt"] and "engine down" in rep.notes[0]
    monkeypatch.setattr(copypull, "fill_volume", real)
    assert session.sync(client).pulled == ["a.txt"]


def test_the_copy_is_synced_before_and_after_an_mcp_call(monkeypatch):
    from ai_runtime_rex.core.tools import mcp_tool
    calls = []
    monkeypatch.setattr(mcp_tool, "turn_end", lambda: calls.append("sync"))

    class Server:
        def call_tool(self, name, args):
            calls.append("call")
            if args.get("boom"):
                raise RuntimeError("boom")
            return {"content": [{"type": "text", "text": "ok"}]}

    tool = mcp_tool.McpTool("s", Server(), "t", "", {})
    assert tool.execute() == "ok" and calls == ["sync", "call", "sync"]
    calls.clear()
    with pytest.raises(RuntimeError):
        tool.execute(boom=True)
    assert calls == ["sync", "call", "sync"]
    calls.clear()
    mcp_tool.McpTool("s", Server(), "t", "", {}, read_only=True).execute()
    assert calls == ["sync", "call"]


def test_read_only_paths_never_reach_the_host(pair):
    session, client, ws, vol = pair
    session.settings = CopySettings.from_config({"read_only": ["Core/hooks/", "a.txt"]})
    (vol / "core/HOOKS/deep").mkdir(parents=True)
    (vol / "core/HOOKS/deep/x.py").write_text("agent\n")
    (vol / "core/hooks2.py").write_text("agent\n")
    (vol / "a.txt").write_text("agent version\n")
    rep = session.sync(client, approve=lambda *a: True)  # not even with a yes to everything
    assert rep.applied == ["core/hooks2.py"]
    assert sorted(p for p, _ in rep.refused) == ["a.txt", "core/HOOKS/deep/x.py"]
    assert "read-only" in rep.format()
    assert (ws / "a.txt").read_text() == "a.txt one\n" and not (ws / "core/HOOKS").exists()
    (vol / "a.txt").unlink()
    assert [p for p, _ in session.sync(client).refused] == ["a.txt"] and (ws / "a.txt").exists()


def test_read_only_except_names_exact_files():
    settings = CopySettings.from_config({"read_only": ["Tools"], "read_only_except": ["tools/kb.py"]})
    assert not settings.is_read_only("tools/kb.py") and not settings.is_read_only("tools2/x.py")
    for path in ("tools", "tools/json.py", "tools/kb.py/x", "tools/KB.py", "tools/__pycache__/kb.cpython-312.pyc"):
        assert settings.is_read_only(path), path


@pytest.mark.parametrize("key", ["read_only", "read_only_except"])
@pytest.mark.parametrize("bad", ["core", ["/etc"], ["../x"], [""], [7], {"a": 1}])
def test_a_wrong_read_only_list_is_an_error(key, bad):
    with pytest.raises(ValueError):
        CopySettings.from_config({key: bad})


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


def settled(session, client, ws, vol):
    report = session.sync(client, approve=lambda *a: True)
    assert not report.notes and not report.conflicts and not report.applied, report.format()
    assert tree(vol) == tree(ws)
    assert session.sync(client).empty and client.ws_changes(1 << 20) == []


def test_files_replaced_by_folders_and_folders_by_files_on_the_host(pair):
    session, client, ws, vol = pair
    (ws / "dir/deep").mkdir(parents=True)
    (ws / "dir/deep/one.txt").write_text("one\n")
    (ws / "-odd name").write_text("odd\n")
    settled(session, client, ws, vol)
    (ws / "a.txt").unlink()
    (ws / "a.txt").mkdir()
    (ws / "a.txt/inner.txt").write_text("inner\n")
    shutil.rmtree(ws / "dir")
    (ws / "dir").write_text("dir is a file now\n")
    (ws / "-odd name").unlink()
    settled(session, client, ws, vol)
    shutil.rmtree(ws / "a.txt")
    (ws / "a.txt").write_text("a file again\n")
    settled(session, client, ws, vol)


def test_leftovers_in_a_folder_the_host_turned_into_a_file(pair):
    session, client, ws, vol = pair
    (ws / "dir").mkdir()
    (ws / "dir/x.txt").write_text("x\n")
    session.sync(client)
    (vol / "dir/empty").mkdir()  # nothing the sync can list
    shutil.rmtree(ws / "dir")
    (ws / "dir").write_text("a file now\n")
    settled(session, client, ws, vol)


def test_agent_work_in_a_folder_is_dealt_with_before_the_folder_goes(pair):
    session, client, ws, vol = pair
    (ws / "dir").mkdir()
    (ws / "dir/x.txt").write_text("x\n")
    session.sync(client)
    (vol / "dir/Makefile").write_text("agent: held\n")
    shutil.rmtree(ws / "dir")
    (ws / "dir").write_text("a file now\n")
    for _ in range(2):
        report = session.sync(client)  # held: it stays in the copy, so the folder stays too
        assert [h[0] for h in report.held] == ["dir/Makefile"] and not report.notes, report.format()
        assert (vol / "dir/Makefile").read_text() == "agent: held\n"


def test_a_refused_read_only_change_is_not_forgotten(pair):
    """Told once in full, then as one line at every sync for as long as the copy differs from the host (0.5.5)."""
    session, client, ws, vol = pair
    session.settings = CopySettings.from_config({"read_only": ["a.txt"]})
    (vol / "a.txt").write_text("agent version\n")
    assert [p for p, _ in session.sync(client).refused] == ["a.txt"]
    for _ in range(2):
        report = session.sync(client)
        assert not report.refused and "1 change(s) to read-only paths" in report.format()
    (vol / "a.txt").write_text("another agent version\n")
    assert [p for p, _ in session.sync(client).refused] == ["a.txt"]  # new content: listed again
    (vol / "a.txt").write_text((ws / "a.txt").read_text())  # the agent undoes it
    assert session.sync(client).empty and client.ws_changes(1 << 20) == []
    assert (ws / "a.txt").read_text() == "a.txt one\n"


def test_an_os_error_after_files_have_landed_keeps_the_report(pair, monkeypatch):
    session, client, ws, vol = pair

    def broken(*a, **k):
        raise OSError("disk gone")

    (vol / "b.txt").write_text("agent edit of b\n")
    monkeypatch.setattr(copypull, "plan_copy", broken)
    report = session.sync(client)
    assert report.applied == ["b.txt"] and "disk gone" in report.notes[0]


def test_a_failed_acknowledgement_after_files_have_landed_keeps_the_report(pair):
    session, client, ws, vol = pair
    real = client.ws_ack

    def broken(entries):
        raise TimeoutError("guard did not answer")

    (vol / "b.txt").write_text("agent edit of b\n")
    client.ws_ack = broken
    report = session.sync(client)
    assert report.applied == ["b.txt"] and "guard did not answer" in report.notes[0]
    client.ws_ack = real
    again = session.sync(client)
    assert again.identical == 1 and not again.conflicts and session.sync(client).empty


@pytest.mark.parametrize("written", ["./core/hooks", "core\\hooks", ".\\Core\\Hooks\\", "core/hooks/"])
def test_the_usual_spellings_of_a_read_only_path_mean_the_same(written):
    assert CopySettings.from_config({"read_only": [written]}).read_only == ("core/hooks",)


def test_a_wrong_read_only_entry_is_named_in_the_error():
    with pytest.raises(ValueError, match="'../up'"):
        CopySettings.from_config({"read_only": ["core", "../up"]})


def test_a_sync_resolves_only_the_files_that_differ(pair, monkeypatch):
    """The expensive checks (real path, git dir) run for new and changed files only; the limits count every file."""
    from rex_tools.guard import copyin

    session, client, ws, vol = pair
    checked = []
    real = copyin._skip_reason
    monkeypatch.setattr(copyin, "_skip_reason", lambda w, name, *rest: checked.append(name) or real(w, name, *rest))
    assert session.sync(client).empty and checked == []
    (ws / "a.txt").write_text("a.txt, longer now\n")
    assert session.sync(client).pulled == ["a.txt"] and checked == ["a.txt"]
    session.settings = CopySettings(max_files=2)
    assert "3 files to copy; the limit is 2" in session.sync(client).notes[0]


def test_a_removal_that_fails_in_the_container_is_a_note(pair):
    session, client, ws, vol = pair
    (ws / "d.txt").unlink()
    (vol / "d.txt").unlink()
    (vol / "d.txt").mkdir()  # rm -f refuses a folder; the manifest still has the file
    (vol / "d.txt/keep").write_text("x")
    with pytest.raises(CopyError, match="cannot remove"):
        copypull._remove(session.engine, client.container_name, ["gd.txt"], 30)


def saved(tmp_path):
    return {p.relative_to(tmp_path / "state/conflicts").as_posix(): p.read_text()
            for p in (tmp_path / "state/conflicts").rglob("*") if p.is_file()}


def test_edits_in_a_folder_the_host_turned_into_a_file_are_saved(pair, tmp_path):
    session, client, ws, vol = pair
    (ws / "x").mkdir()
    (ws / "x/y.txt").write_text("y\n")
    session.sync(client)
    (vol / "x/y.txt").write_text("agent edit\n")
    (vol / "x/new.txt").write_text("agent new\n")
    shutil.rmtree(ws / "x")
    (ws / "x").write_text("now a file\n")
    report = session.sync(client, approve=lambda *a: True)
    assert sorted(p for p, _ in report.refused) == ["x/new.txt", "x/y.txt"] and "saved at" in report.format()
    assert saved(tmp_path) == {"x/y.txt": "agent edit\n", "x/new.txt": "agent new\n"}
    session.sync(client)
    assert (vol / "x").read_text() == "now a file\n"


def test_an_edit_of_a_file_the_host_turned_into_a_folder_is_saved(pair, tmp_path):
    session, client, ws, vol = pair
    (vol / "a.txt").write_text("agent edit\n")
    (ws / "a.txt").unlink()
    (ws / "a.txt").mkdir()
    (ws / "a.txt/k").write_text("k\n")
    assert [p for p, _ in session.sync(client).refused] == ["a.txt"]
    assert saved(tmp_path) == {"a.txt": "agent edit\n"}


def test_a_write_between_the_listing_and_the_removal_keeps_the_folder(pair):
    session, client, ws, vol = pair
    (ws / "x").mkdir()
    (ws / "x/y.txt").write_text("y\n")
    session.sync(client)
    shutil.rmtree(ws / "x")
    (ws / "x").write_text("now a file\n")
    real = client.ws_changes
    seen = []

    def listing(limit):
        out = real(limit)
        if not seen:  # a background process writes right after the sync has listed the changes
            (vol / "x/late.txt").write_text("late\n")
        seen.append(limit)
        return out

    client.ws_changes = listing
    session.sync(client)
    assert (vol / "x/late.txt").read_text() == "late\n"


def test_a_locked_host_file_is_tried_again_and_not_acknowledged(pair, monkeypatch):
    """A scanner or an editor holds the file (Windows: ``os.replace`` raises): the change must not be lost."""
    from rex_tools.guard import copyapply

    session, client, ws, vol = pair
    real = copyapply.os.replace
    held = []

    def locked(src, dst):
        held.append(dst)
        raise PermissionError(13, "held by another program")

    monkeypatch.setattr(copyapply.os, "replace", locked)
    (vol / "a.txt").write_text("agent work\n")
    for _ in range(2):
        report = session.sync(client)
        assert [p for p, _ in report.retry] == ["a.txt"] and not report.refused and not report.pulled
    monkeypatch.setattr(copyapply.os, "replace", real)
    assert session.sync(client).applied == ["a.txt"] and (ws / "a.txt").read_text() == "agent work\n"


@pytest.mark.parametrize("name, tries", [("nt", 3), ("posix", 1)])
def test_a_short_lock_on_windows_is_waited_out(tmp_path, monkeypatch, name, tries):
    from rex_tools.guard import copyapply

    calls = []

    def twice_locked():
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "held")

    monkeypatch.setattr(copyapply.time, "sleep", lambda s: None)
    monkeypatch.setattr(copyapply, "_ON_WINDOWS", name == "nt")
    if name == "nt":
        copyapply.retry_locked(twice_locked)
    else:
        with pytest.raises(PermissionError):
            copyapply.retry_locked(twice_locked)
    assert len(calls) == tries


@pytest.mark.parametrize("agent", ["edit", "delete"])
def test_a_host_change_with_the_same_size_and_time_is_never_overwritten(pair, agent):
    session, client, ws, vol = pair
    st = (ws / "a.txt").stat()
    (ws / "a.txt").write_text("a.txt two\n")  # as long as "a.txt one\n"
    os.utime(ws / "a.txt", ns=(st.st_atime_ns, st.st_mtime_ns))
    session.sync(client)
    (vol / "a.txt").write_text("agent version\n") if agent == "edit" else (vol / "a.txt").unlink()
    report = session.sync(client)
    assert [p for p, _ in report.conflicts] == ["a.txt"] and (ws / "a.txt").read_text() == "a.txt two\n"
