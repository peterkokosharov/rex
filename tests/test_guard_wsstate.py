# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Container side of the copy mode (guard/wsstate.py): the manifest, the change list and the ack."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "guard" / "wsstate.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("guard_wsstate_under_test", SRC)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "a.txt").write_text("one")
    (root / "src" / "b.py").write_text("two")
    return root


@pytest.fixture
def state_dir(tmp_path):
    return tmp_path / "state"  # a folder outside the workspace, like the state volume of the guard


def paths(changes):
    return sorted((c["op"], c["path"]) for c in changes)


def test_snapshot_then_nothing_changed(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    assert state.changes(1 << 20) == []
    assert (state_dir / mod._MANIFEST_NAME).exists()
    assert not list(ws.glob("*manifest*"))  # nothing of it in the workspace the agent sees


def test_add_modify_delete_are_listed_with_sha256(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / "a.txt").write_text("changed!")
    (ws / "src" / "b.py").unlink()
    (ws / "new.txt").write_text("fresh")
    changes = {c["path"]: c for c in state.changes(1 << 20)}
    assert paths(changes.values()) == [("add", "new.txt"), ("del", "src/b.py"), ("mod", "a.txt")]
    assert changes["new.txt"]["sha256"] == hashlib.sha256(b"fresh").hexdigest()
    assert changes["new.txt"]["kind"] == "f" and changes["new.txt"]["size"] == 5


def test_ack_makes_the_listed_state_the_new_baseline(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / "new.txt").write_text("fresh")
    listed = state.changes(1 << 20)
    assert state.ack(listed) == 1
    assert state.changes(1 << 20) == []
    (ws / "new.txt").write_text("fresher")  # a change after the ack is a new change
    assert paths(state.changes(1 << 20)) == [("mod", "new.txt")]


def test_a_file_changed_after_listing_is_listed_again_after_ack_of_the_old_values(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / "a.txt").write_text("v2")
    listed = state.changes(1 << 20)
    (ws / "a.txt").write_text("v3-longer")  # changed between the listing and the ack
    state.ack(listed)
    assert paths(state.changes(1 << 20)) == [("mod", "a.txt")]


def test_touch_without_change_is_not_reported_once_a_hash_is_known(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / "a.txt").write_text("v2")
    state.ack(state.changes(1 << 20))
    (ws / "a.txt").write_text("v2")  # same bytes, new mtime
    os.utime(ws / "a.txt", ns=(10**18, 10**18))
    assert state.changes(1 << 20) == []


def test_git_folders_in_any_spelling_are_never_listed(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    for rel in (".GIT/config", ".git/commondir", "sub/.Git/hooks/pre-commit", ".git.", "x/GIT~1/y"):
        p = ws / rel
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("planted")
        except OSError:
            continue
    changes = state.changes(1 << 20)
    assert changes and all(c["kind"] == "g" for c in changes)  # reported, so the host refuses them visibly
    assert not any("/" in c["path"] and c["path"].split("/")[-1] == "config" for c in changes)  # never entered


def test_symlinks_and_special_names_are_reported_with_their_kind(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    try:
        os.symlink("/etc/passwd", ws / "link")
        os.symlink(ws / "src", ws / "dirlink", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlink support")
    kinds = {c["path"]: c["kind"] for c in state.changes(1 << 20)}
    assert kinds == {"link": "l", "dirlink": "l"}


def test_big_files_are_listed_without_a_hash(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / "big.bin").write_bytes(b"x" * 100)
    change = state.changes(10)[0]
    assert change["size"] == 100 and change["sha256"] == ""


def test_the_manifest_survives_a_restart(mod, ws, state_dir):
    first = mod._CopyState(ws, state_dir)
    first.ensure_snapshot()
    (ws / "a.txt").write_text("edited while the guard was down")
    second = mod._CopyState(ws, state_dir)
    second.ensure_snapshot()  # does not take a new snapshot
    assert paths(second.changes(1 << 20)) == [("mod", "a.txt")]


def test_missing_manifest_is_an_error_not_a_silent_full_sync(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    with pytest.raises(mod.WorkspaceError):
        state.changes(1 << 20)


def test_a_restart_without_the_manifest_does_not_take_a_new_snapshot(mod, ws, state_dir):
    mod._CopyState(ws, state_dir).ensure_snapshot()
    (ws / "a.txt").write_text("unsynced work")
    (state_dir / mod._MANIFEST_NAME).unlink()  # the file is gone before the guard restarts
    second = mod._CopyState(ws, state_dir)
    second.ensure_snapshot(first=False)  # a later container: no silent re-baseline
    with pytest.raises(mod.WorkspaceError):
        second.changes(1 << 20)


def test_deleting_the_manifest_file_does_not_break_the_running_guard(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (state_dir / mod._MANIFEST_NAME).unlink()
    (ws / "a.txt").write_text("edited")
    assert paths(state.changes(1 << 20)) == [("mod", "a.txt")]  # the manifest is in memory
    state.ack(state.changes(1 << 20))
    assert (state_dir / mod._MANIFEST_NAME).exists()  # written again at the next ack
    assert state.changes(1 << 20) == []


def test_a_workspace_file_named_like_the_manifest_is_an_ordinary_file(mod, ws, state_dir):
    state = mod._CopyState(ws, state_dir)
    state.ensure_snapshot()
    (ws / mod._MANIFEST_NAME).write_text("{}")
    assert paths(state.changes(1 << 20)) == [("add", mod._MANIFEST_NAME)]
