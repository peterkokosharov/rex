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


def no_space(*a, **k):
    raise OSError(28, "No space left on device")


def failing(how, client, monkeypatch):
    if how == "save":
        monkeypatch.setattr(syncmod, "apply_change", lambda *a: "retry: PermissionError")
        monkeypatch.setattr(syncmod, "save_copy", no_space)
    elif how == "fetch":
        problem = "changed while syncing; it comes with the next sync"
        monkeypatch.setattr(syncmod, "fetch_files", lambda *a: Fetched(problems={"a.txt": problem}))
    else:
        def boom(limit):
            raise RuntimeError("guard gone") if how == "gone" else TimeoutError("timed out")

        client.ws_changes = boom


@pytest.mark.parametrize("how", ["save", "fetch", "gone", "timeout"])
def test_unsaved_work_keeps_the_volume(ending, monkeypatch, tmp_path, how):
    session, client, ws, vol, removed, end = ending
    (vol / "a.txt").write_text("AGENT\n")
    failing(how, client, monkeypatch)
    text, _, err = end()
    assert not removed and "next sync" not in text + err
    assert f"volume {session.volume} is KEPT" in err and f"-v {session.volume}:/workspace:ro" in err
    assert f"volume rm {session.volume} {session.state_volume}" in err
    assert f'> "{tmp_path.parent / session.volume}.tar"' in err  # outside the project
    assert f"delete {tmp_path / 'kept' / session.volume}" in err
    assert (tmp_path / "kept" / session.volume).exists()


def test_ctrl_c_in_the_last_sync_keeps_the_volume(ending, tmp_path, capsys):
    session, client, ws, vol, removed, end = ending

    def interrupt(limit):
        raise KeyboardInterrupt

    client.ws_changes = interrupt
    with pytest.raises(KeyboardInterrupt):
        session.close(client)
    assert not removed and "is KEPT" in capsys.readouterr().err and (tmp_path / "kept" / session.volume).exists()


def test_a_clean_end_leaves_no_mark(ending, tmp_path):
    session, client, ws, vol, removed, end = ending
    (vol / "a.txt").write_text("AGENT\n")
    end()
    assert removed and not list((tmp_path / "kept").glob("*"))


def engine_with(monkeypatch, volumes):
    gone = []

    def run(engine, args, timeout=60):
        if args[:2] == ["volume", "rm"]:
            gone.append(args[-1])
        return subprocess.CompletedProcess(args, 0, "".join(f"{v}\n" for v in volumes), "")

    monkeypatch.setattr(copyvol, "_run", run)
    return gone


def test_the_sweep_leaves_a_kept_volume_and_the_next_start_names_it(tmp_path, monkeypatch, capsys):
    """A mark is never dropped because the current engine does not list the volume: it may be another engine's."""
    from rex_tools.guard import copyend

    name, other = "rex-copy-99999999-1", "rex-copy-99999998-1"
    gone = engine_with(monkeypatch, [name, f"{name}-state", other])
    session_dir = tmp_path / "copy-sessions" / "1234"
    assert copyend.mark_kept(session_dir, name) and copyend.mark_kept(session_dir, "rex-copy-99999997-1")
    kept = copyend.kept_volumes(session_dir)
    assert copyvol.sweep_stale("docker", lambda pid: False, kept) == [other] and gone == [other]
    copyend.announce_kept("docker", "img", session_dir)
    err = capsys.readouterr().err
    assert name in err and "rex-copy-99999997-1" in err
    assert copyend.kept_volumes(session_dir) == {name, "rex-copy-99999997-1"}


def test_a_new_session_does_not_reuse_the_name_of_a_kept_volume(tmp_path):
    from rex_tools.guard import copyend

    session_dir = tmp_path / "copy-sessions" / "1234"
    copyend.mark_kept(session_dir, copyvol.volume_name())
    assert copyend.free_names(session_dir) == (copyvol.volume_name(number=2),
                                               copyvol.volume_name(number=2, state=True))


def test_old_session_folders_are_pruned_but_not_the_marks(tmp_path):
    from rex_tools.guard import copyend
    from rex_tools.guard.copyclean import prune_sessions

    root = tmp_path / "copy-sessions"
    copyend.mark_kept(root / "1234", "rex-copy-99999999-1")
    prune_sessions(root, root / "1234", keep_sessions=1, keep_days=0, now=10**12, is_alive=lambda pid: False)
    assert copyend.kept_volumes(root / "1234") == {"rex-copy-99999999-1"}
