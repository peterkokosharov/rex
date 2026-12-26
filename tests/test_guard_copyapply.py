# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Host side of the copy mode: target checks, the conflict matrix and the atomic write."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import pytest

from ai_runtime_rex.core.guard.changeset import Entry
from ai_runtime_rex.core.guard.copyapply import (
    ApplyContext, apply_change, check_target, file_sha256, host_is_case_insensitive, unchanged_since, write_atomic,
)
from ai_runtime_rex.core.guard.copyin import HostState


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ent(path, data=b"new", op="mod"):
    return Entry(path, op, "f", len(data), 1, sha(data))


def staged(tmp_path, data=b"new"):
    p = tmp_path / "_staged"
    p.write_bytes(data)
    return p


def base_of(path: Path) -> HostState:
    st = path.stat()
    return HostState(st.st_size, st.st_mtime_ns, file_sha256(path))


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def ctx_for(ws, tmp_path, baseline=None, gitdirs=None, insensitive=False):
    return ApplyContext(ws, baseline if baseline is not None else {}, gitdirs or [], tmp_path / "aside", insensitive)


def symlink_or_skip(link: Path, target: Path):
    """A symlink, or on Windows without the privilege a junction (a reparse point, like what rex must refuse)."""
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32" and target.is_dir():
        import subprocess
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if done.returncode == 0:
            return
    pytest.skip("no symlink or junction support")


# --- matrix: H == B -> apply ---

def test_unchanged_host_file_is_overwritten_atomically(ws, tmp_path):
    f = ws / "a.txt"
    f.write_bytes(b"old")
    c = ctx_for(ws, tmp_path, {"a.txt": base_of(f)})
    assert apply_change(c, ent("a.txt"), staged(tmp_path)) == "applied"
    assert f.read_bytes() == b"new"
    assert c.baseline["a.txt"].sha256 == sha(b"new")
    assert not [p for p in ws.iterdir() if p.name.endswith(".tmp")]


def test_new_file_creates_parent_folders(ws, tmp_path):
    c = ctx_for(ws, tmp_path)
    assert apply_change(c, ent("d/e/f.txt", op="add"), staged(tmp_path)) == "applied"
    assert (ws / "d/e/f.txt").read_bytes() == b"new"


# --- matrix: H == container -> nothing to do ---

def test_same_edit_on_both_sides_is_identical(ws, tmp_path):
    f = ws / "a.txt"
    f.write_bytes(b"new")
    c = ctx_for(ws, tmp_path, {"a.txt": HostState(3, 0, sha(b"old"))})
    assert apply_change(c, ent("a.txt"), staged(tmp_path)) == "identical"
    assert c.baseline["a.txt"].sha256 == sha(b"new")


# --- matrix: both changed -> conflict, host kept, container version aside ---

def test_host_changed_and_container_changed_is_a_conflict(ws, tmp_path):
    f = ws / "a.txt"
    f.write_bytes(b"user edit")
    c = ctx_for(ws, tmp_path, {"a.txt": HostState(3, 0, sha(b"old"))})
    result = apply_change(c, ent("a.txt"), staged(tmp_path, b"agent"))
    assert result.startswith("conflict") and "saved at" in result
    assert f.read_bytes() == b"user edit"
    assert (tmp_path / "aside" / "a.txt").read_bytes() == b"agent"


def test_container_added_file_that_exists_on_the_host_is_a_conflict(ws, tmp_path):
    (ws / "a.txt").write_bytes(b"mine")
    c = ctx_for(ws, tmp_path)
    assert apply_change(c, ent("a.txt", op="add"), staged(tmp_path)).startswith("conflict")
    assert (ws / "a.txt").read_bytes() == b"mine"


def test_user_deleted_the_file_and_container_edited_it_is_a_conflict(ws, tmp_path):
    c = ctx_for(ws, tmp_path, {"a.txt": HostState(3, 0, sha(b"old"))})
    assert apply_change(c, ent("a.txt"), staged(tmp_path)).startswith("conflict")
    assert not (ws / "a.txt").exists()


def test_mtime_touch_without_content_change_is_not_a_host_change(ws, tmp_path):
    f = ws / "a.txt"
    f.write_bytes(b"old")
    b = base_of(f)
    os.utime(f, ns=(b.mtime_ns + 5_000_000_000, b.mtime_ns + 5_000_000_000))
    assert unchanged_since(f, b)


# --- deletes ---

def test_delete_of_an_unchanged_file(ws, tmp_path):
    f = ws / "gone.txt"
    f.write_bytes(b"x")
    c = ctx_for(ws, tmp_path, {"gone.txt": base_of(f)})
    assert apply_change(c, Entry("gone.txt", "del", "f", 0, 0, ""), None) == "applied"
    assert not f.exists() and "gone.txt" not in c.baseline


def test_delete_of_a_file_the_user_changed_is_a_conflict_and_keeps_it(ws, tmp_path):
    f = ws / "gone.txt"
    f.write_bytes(b"edited")
    c = ctx_for(ws, tmp_path, {"gone.txt": HostState(1, 0, sha(b"x"))})
    assert apply_change(c, Entry("gone.txt", "del", "f", 0, 0, ""), None).startswith("conflict")
    assert f.exists()


def test_delete_of_an_already_gone_file_is_identical(ws, tmp_path):
    c = ctx_for(ws, tmp_path, {"gone.txt": HostState(1, 0, "x")})
    assert apply_change(c, Entry("gone.txt", "del", "f", 0, 0, ""), None) == "identical"


# --- target checks ---

def test_parent_symlink_is_refused(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_or_skip(ws / "link", outside)
    c = ctx_for(ws, tmp_path)
    result = apply_change(c, ent("link/x.txt", op="add"), staged(tmp_path))
    assert result.startswith("refused") and "symlink" in result
    assert not (outside / "x.txt").exists()


def test_final_symlink_is_refused(ws, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"keep")
    symlink_or_skip(ws / "a.txt", outside)
    assert apply_change(ctx_for(ws, tmp_path), ent("a.txt"), staged(tmp_path)).startswith("refused")
    assert outside.read_bytes() == b"keep"


def test_parent_that_is_a_file_is_refused(ws, tmp_path):
    (ws / "f").write_bytes(b"x")
    assert apply_change(ctx_for(ws, tmp_path), ent("f/g.txt", op="add"), staged(tmp_path)).startswith("refused")


def test_directory_in_the_way_is_refused(ws, tmp_path):
    (ws / "a.txt").mkdir()
    assert apply_change(ctx_for(ws, tmp_path), ent("a.txt"), staged(tmp_path)).startswith("refused")


def test_path_resolving_into_the_git_dir_is_refused(ws, tmp_path):
    gitdir = ws / "gitstore"
    gitdir.mkdir()
    reason = check_target(ctx_for(ws, tmp_path, gitdirs=[gitdir.resolve()]), "gitstore/hooks/pre-commit")
    assert reason is not None and "git" in reason


def test_path_outside_the_workspace_is_refused(ws, tmp_path):
    reason = check_target(ctx_for(ws, tmp_path), "../escape.txt")
    assert reason is not None and "outside" in reason


def test_case_variant_of_an_existing_path_is_refused_on_a_case_insensitive_host(ws, tmp_path):
    (ws / "Src").mkdir()
    (ws / "Src" / "Readme.md").write_bytes(b"x")
    c = ctx_for(ws, tmp_path, insensitive=True)
    assert "letter case" in (check_target(c, "src/new.txt") or "")
    assert "letter case" in (check_target(c, "Src/README.md") or "")
    assert check_target(c, "Src/Readme.md") is None
    assert check_target(ctx_for(ws, tmp_path, insensitive=False), "src/new.txt") is None


def test_unwritable_target_is_reported_not_raised(ws, tmp_path, monkeypatch):
    import ai_runtime_rex.core.guard.copyapply as mod

    def boom(*a, **k):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(mod, "write_atomic", boom)
    assert apply_change(ctx_for(ws, tmp_path), ent("a.txt", op="add"), staged(tmp_path)).startswith("retry")


# --- atomic write ---

def test_failed_write_leaves_the_old_file_and_no_temp(ws, tmp_path, monkeypatch):
    f = ws / "a.txt"
    f.write_bytes(b"old")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        write_atomic(f, staged(tmp_path), False)
    assert f.read_bytes() == b"old" and [p.name for p in ws.iterdir()] == ["a.txt"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_exec_bit_follows_the_container(ws, tmp_path):
    f = ws / "run.sh"
    f.write_bytes(b"#!/bin/sh\n")
    f.chmod(0o644)
    write_atomic(f, staged(tmp_path), True)
    assert f.stat().st_mode & 0o111


def test_case_probe_on_this_host_does_not_write(ws):
    before = sorted(os.listdir(ws.parent))
    host_is_case_insensitive(ws)
    assert sorted(os.listdir(ws.parent)) == before
