# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""One copy sync end to end with a fake guard client and a fake fetch: held files, big files, bulk limits,
conflicts, refusals, acknowledgement, dry run, and the sync points (turn end, git, command, session end)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ai_runtime_rex.core.guard import copyhooks, sync as syncmod
from ai_runtime_rex.core.guard.changeset import Fetched
from ai_runtime_rex.core.guard.copyin import CopySettings, HostState
from ai_runtime_rex.core.guard.sync import CopySession


def sha(b):
    return hashlib.sha256(b).hexdigest()


class FakeClient:
    container_name = "ctr"

    def __init__(self, changes):
        self.changes, self.acked, self.stopped = changes, [], False

    def ws_changes(self, max_file_bytes):
        return self.changes

    def ws_ack(self, entries):
        self.acked.extend(entries)

    def stop(self):
        self.stopped = True


def change(path, data=b"x", op="mod", kind="f", size=None):
    return {"path": path, "op": op, "kind": kind, "size": len(data) if size is None else size, "mtime_ns": 1,
            "sha256": sha(data) if op != "del" else ""}


@pytest.fixture
def env(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    session = CopySession("eng", ws, CopySettings(sync_max_file_bytes=100, sync_max_bytes=1000, sync_max_deletes=2),
                          tmp_path / "state")
    contents = {}
    fetches = []

    def fake_fetch(engine, container, entries, staging, timeout):
        fetches.append([e.path for e in entries])
        out = Fetched()
        for i, e in enumerate(entries):
            data = contents.get(e.path, b"x")
            f = staging / f"f{i}"
            f.write_bytes(data)
            out.staged[e.path] = f
            out.modes[e.path] = 0o644
        return out

    monkeypatch.setattr(syncmod, "fetch_files", fake_fetch)
    return session, ws, contents, fetches


def acked_paths(client):
    return sorted(e["path"] for e in client.acked)


def test_plain_change_lands_and_is_acknowledged(env):
    session, ws, contents, _ = env
    contents["a.txt"] = b"hello"
    c = FakeClient([change("a.txt", b"hello", op="add"), change("d/b.txt", b"x", op="add")])
    rep = session.sync(c)
    assert (ws / "a.txt").read_bytes() == b"hello" and (ws / "d/b.txt").exists()
    assert sorted(rep.applied) == ["a.txt", "d/b.txt"] and acked_paths(c) == ["a.txt", "d/b.txt"]
    assert "2 applied" in rep.format()


def test_review_list_file_is_held_without_a_terminal_and_never_lands(env, tmp_path):
    session, ws, contents, _ = env
    contents[".pre-commit-config.yaml"] = b"repos: []\n"
    c = FakeClient([change(".pre-commit-config.yaml", b"repos: []\n", op="add")])
    rep = session.sync(c, approve=None)
    assert not (ws / ".pre-commit-config.yaml").exists()
    assert rep.held and ".pre-commit-config.yaml" in rep.held[0][0] and not rep.applied
    assert acked_paths(c) == []  # shows up again at the next sync
    saved = tmp_path / "state" / "held" / ".pre-commit-config.yaml"
    assert saved.read_bytes() == b"repos: []\n"
    assert "HELD" in rep.format() and str(saved) in rep.format()


def test_review_list_file_lands_after_a_yes_with_the_diff_shown(env):
    session, ws, contents, _ = env
    old = b'{"scripts": {}}\n'
    (ws / "package.json").write_bytes(old)
    session.baseline["package.json"] = HostState(len(old), (ws / "package.json").stat().st_mtime_ns, sha(old))
    contents["package.json"] = b'{"scripts": {"x": "y"}}\n'
    asked = []

    def yes(kind, title, detail):
        asked.append((kind, title, detail))
        return True

    c = FakeClient([change("package.json", contents["package.json"])])
    rep = session.sync(c, approve=yes)
    assert rep.applied == ["package.json"]
    assert asked[0][0] == "held" and "+" in asked[0][2] and "scripts" in asked[0][2]


def test_a_no_keeps_it_held_and_declined_per_file(env):
    session, ws, contents, _ = env
    c = FakeClient([change(".envrc", b"export X=1\n", op="add"), change("ok.txt", op="add")])
    contents[".envrc"] = b"export X=1\n"
    rep = session.sync(c, approve=lambda *a: False)
    assert [h[0] for h in rep.held] == [".envrc"] and rep.applied == ["ok.txt"]
    assert not (ws / ".envrc").exists()


def test_big_file_is_not_fetched_and_held_without_approval(env):
    session, ws, contents, fetches = env
    c = FakeClient([change("big.bin", b"", op="add", size=101)])
    rep = session.sync(c)
    assert fetches == [[]] or fetches == []
    assert rep.held and "above the per-file limit" in rep.held[0][1] and not (ws / "big.bin").exists()


def test_big_file_lands_after_approval(env):
    session, ws, contents, fetches = env
    contents["big.bin"] = b"y" * 101
    c = FakeClient([{"path": "big.bin", "op": "add", "kind": "f", "size": 101, "mtime_ns": 1, "sha256": sha(b"y" * 101)}])
    rep = session.sync(c, approve=lambda kind, *a: kind == "big")
    assert fetches == [["big.bin"]] and rep.applied == ["big.bin"]


def test_too_many_deletes_wait_for_approval_as_a_whole(env):
    session, ws, contents, _ = env
    for n in "abc":
        (ws / f"{n}.txt").write_text("x")
    c = FakeClient([change(f"{n}.txt", op="del") for n in "abc"])
    rep = session.sync(c, approve=None)
    assert sorted(p.name for p in ws.iterdir()) == ["a.txt", "b.txt", "c.txt"]
    assert rep.held == [("(whole sync)", "large sync: 3 deletions (limit 2)")]


def test_too_many_deletes_go_through_after_a_yes(env):
    session, ws, contents, _ = env
    for n in "abc":
        (ws / f"{n}.txt").write_text("x")
        st = (ws / f"{n}.txt").stat()
        session.baseline[f"{n}.txt"] = HostState(st.st_size, st.st_mtime_ns, sha(b"x"))
    c = FakeClient([change(f"{n}.txt", op="del") for n in "abc"])
    rep = session.sync(c, approve=lambda kind, *a: kind == "bulk")
    assert len(rep.applied) == 3 and not list(ws.iterdir())


def test_total_bytes_over_the_limit_wait_for_approval(env):
    session, ws, contents, _ = env
    c = FakeClient([change(f"f{i}.txt", b"z" * 90, op="add") for i in range(12)])  # 1080 > 1000
    rep = session.sync(c)
    assert rep.held and "bytes" in rep.held[0][1] and not list(ws.iterdir())


def test_refused_entries_are_reported_acknowledged_and_never_written(env):
    session, ws, contents, fetches = env
    c = FakeClient([change(".GIT/config", op="add"), change("../x", op="add"), change("l", kind="l"),
                    change("ok.txt", op="add")])
    rep = session.sync(c)
    assert sorted(p for p, _ in rep.refused) == ["../x", ".GIT/config", "l"] or len(rep.refused) == 3
    assert fetches == [["ok.txt"]]
    assert (ws / "ok.txt").exists() and not (ws / ".GIT").exists()
    assert "../x" in acked_paths(c) and "ok.txt" in acked_paths(c)


def test_conflict_keeps_the_host_file_and_saves_the_container_version(env, tmp_path):
    session, ws, contents, _ = env
    (ws / "a.txt").write_text("user")
    session.baseline["a.txt"] = HostState(3, 0, sha(b"old"))
    contents["a.txt"] = b"agent"
    c = FakeClient([change("a.txt", b"agent")])
    rep = session.sync(c)
    assert (ws / "a.txt").read_text() == "user" and rep.conflicts
    assert (tmp_path / "state" / "conflicts" / "a.txt").read_bytes() == b"agent"
    assert "CONFLICT" in rep.format()


def test_a_file_that_changed_during_the_fetch_is_retried_not_acknowledged(env, monkeypatch):
    session, ws, contents, _ = env
    monkeypatch.setattr(syncmod, "fetch_files",
                        lambda *a, **k: Fetched(problems={"a.txt": "changed while syncing"}))
    c = FakeClient([change("a.txt", op="add")])
    rep = session.sync(c)
    assert rep.retry == [("a.txt", "changed while syncing")] and acked_paths(c) == [] and not (ws / "a.txt").exists()


def test_case_collision_in_one_sync_refuses_the_later_name_on_a_case_insensitive_host(env):
    session, ws, contents, _ = env
    session._insensitive = True
    c = FakeClient([change("Readme.md", op="add"), change("README.MD", op="add")])
    rep = session.sync(c)
    assert rep.applied and len(rep.refused) == 1 and "letter case" in rep.refused[0][1]


def test_dry_run_lists_and_touches_nothing(env):
    session, ws, contents, fetches = env
    c = FakeClient([change("a.txt", op="add"), change(".envrc", op="add"), change("../x", op="add")])
    rep = session.sync(c, dry=True)
    assert fetches == [] and not list(ws.iterdir()) and c.acked == []
    assert rep.applied and rep.held and rep.refused and "dry run" in rep.format()


def test_empty_sync_says_nothing_changed(env):
    session, *_ = env
    assert session.sync(FakeClient([])).format() == "copy sync: nothing changed"


def test_report_lists_at_most_twenty_per_section():
    rep = syncmod.SyncReport(applied=[f"f{i}" for i in range(25)])
    assert "and 5 more" in rep.format()


def test_all_answer_is_reset_at_the_start_of_each_sync(env):
    session, ws, contents, _ = env
    begun = []

    def approve(*a):
        return False
    approve.begin = lambda: begun.append(1)  # type: ignore[attr-defined]
    session.sync(FakeClient([]), approve)
    session.sync(FakeClient([]), approve)
    assert begun == [1, 1]


def test_close_syncs_stops_and_removes_the_volume(env, monkeypatch):
    session, ws, contents, _ = env
    removed = []
    monkeypatch.setattr(syncmod, "remove_volume", lambda engine, name: removed.append(name) or True)
    c = FakeClient([change("a.txt", op="add")])
    rep = session.close(c)
    assert (ws / "a.txt").exists() and c.stopped and removed == [session.volume, session.state_volume] and rep.applied == ["a.txt"]


def test_close_keeps_the_volume_when_the_last_sync_fails(env, monkeypatch):
    session, ws, contents, _ = env
    removed = []
    monkeypatch.setattr(syncmod, "remove_volume", lambda engine, name: removed.append(name) or True)

    class Broken(FakeClient):
        def ws_changes(self, n):
            raise RuntimeError("guard gone")
    assert session.close(Broken([])) is None and removed == []  # the work in it is not saved anywhere else


# --- the sync points ---

class _Settings:
    sync_mode = "turn"


class _Client(FakeClient):
    def __init__(self, session, mode="turn"):
        super().__init__([])
        self.copy_session, self.copy = session, CopySettings(sync_mode=mode)


@pytest.fixture
def active(monkeypatch, env):
    import ai_runtime_rex.core.guard as guard
    session = env[0]
    client = _Client(session)
    monkeypatch.setattr(guard, "_guard_client", client)
    return client, session, env[1]


def test_turn_end_syncs_and_prints_when_something_changed(active, capsys):
    client, session, ws = active
    client.changes = [change("a.txt", op="add")]
    copyhooks.turn_end()
    assert (ws / "a.txt").exists() and "1 applied" in capsys.readouterr().err


def test_turn_end_is_silent_when_nothing_changed(active, capsys):
    copyhooks.turn_end()
    assert capsys.readouterr().err == ""


def test_turn_end_does_nothing_in_manual_mode(active, monkeypatch):
    client, session, ws = active
    client.copy = CopySettings(sync_mode="manual")
    client.changes = [change("a.txt", op="add")]
    copyhooks.turn_end()
    assert not (ws / "a.txt").exists()


def test_turn_end_failure_is_reported_never_raised(active, capsys):
    client, *_ = active

    def boom(n):
        raise RuntimeError("engine down")
    client.ws_changes = boom
    copyhooks.turn_end()
    assert "copy sync failed: engine down" in capsys.readouterr().err


def test_git_call_syncs_first_and_a_failed_sync_stops_the_call(active):
    client, session, ws = active
    client.changes = [change("a.txt", op="add")]
    copyhooks.sync_before_git()
    assert (ws / "a.txt").exists()

    def boom(n):
        raise RuntimeError("engine down")
    client.ws_changes = boom
    with pytest.raises(RuntimeError, match="git was not run"):
        copyhooks.sync_before_git()


def test_sync_command_prints_the_report_and_supports_dry(active, capsys):
    client, session, ws = active
    client.changes = [change("a.txt", op="add")]
    assert copyhooks.sync_command({"dry": True}) == 0
    assert "dry run" in capsys.readouterr().out and not (ws / "a.txt").exists()
    assert copyhooks.sync_command({}) == 0
    assert "1 applied" in capsys.readouterr().out


def test_session_end_syncs_and_tells_where_held_files_are(active, capsys, monkeypatch):
    client, session, ws = active
    monkeypatch.setattr(syncmod, "remove_volume", lambda *a: True)
    client.changes = [change(".envrc", b"export X=1\n", op="add")]
    copyhooks.set_approver(None)
    copyhooks.session_end()
    err = capsys.readouterr().err
    assert "HELD" in err and "saved under" in err and client.stopped


def test_without_a_client_every_hook_is_a_no_op(monkeypatch, capsys):
    import ai_runtime_rex.core.guard as guard
    monkeypatch.setattr(guard, "_guard_client", None)
    copyhooks.turn_end()
    copyhooks.session_end()
    assert copyhooks.run_sync() is None
    assert copyhooks.sync_command({}) == 0 and "no copy session" in capsys.readouterr().out
    legacy = type("C", (), {"copy_session": None})()
    monkeypatch.setattr(guard, "_guard_client", legacy)
    copyhooks.turn_end()


# --- the state volume (manifest outside /workspace) and the clean-up at start ---

def test_prepare_creates_both_volumes_prunes_old_sessions_and_removes_both_on_failure(env, monkeypatch):
    session, ws, _, _ = env
    (ws / "a.txt").write_text("a")
    calls = []
    monkeypatch.setattr(syncmod, "sweep_stale", lambda engine, **kw: calls.append("sweep"))
    monkeypatch.setattr(syncmod, "prune_sessions", lambda *a: calls.append(("prune", a[1:])))
    monkeypatch.setattr(syncmod, "create_volume", lambda engine, name: calls.append(("create", name)))
    monkeypatch.setattr(syncmod, "remove_volume", lambda engine, name: calls.append(("remove", name)) or True)

    def fill(engine, image, volume, write, timeout):
        raise syncmod.CopyError("tar failed")
    monkeypatch.setattr(syncmod, "fill_volume", fill)
    with pytest.raises(syncmod.CopyError):
        session.prepare("img")
    assert calls[0] == "sweep" and calls[1][0] == "prune" and calls[1][1][1:] == (10, 7)
    assert ("create", session.volume) in calls and ("create", session.state_volume) in calls
    assert ("remove", session.volume) in calls and ("remove", session.state_volume) in calls
    assert session.state_volume == session.volume + "-state"
