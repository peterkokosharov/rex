# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Copy-in of the guard copy mode: file list, exclusions, limits, tar stream, and the engine volume helpers."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from ai_runtime_rex.core.guard import copyvol
from ai_runtime_rex.core.guard.copynames import has_git_component
from ai_runtime_rex.core.guard.copyin import CopySettings, plan_copy, write_copy_tar
from ai_runtime_rex.core.guard.copyvol import CopyError

GIT = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]


def _git(root: Path, *args: str) -> None:
    subprocess.run([*GIT, *args], cwd=root, check=True, capture_output=True)


def _repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


def test_git_repo_copies_tracked_and_untracked_but_not_ignored(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "1", "src/b.py": "2", ".gitignore": "secret.env\nbuild/\n"})
    (root / "secret.env").write_text("TOKEN=1")
    (root / "build").mkdir()
    (root / "build" / "x.o").write_text("o")
    (root / "new.txt").write_text("untracked")
    plan = plan_copy(root, CopySettings())
    assert plan.files == [".gitignore", "a.txt", "new.txt", "src/b.py"]
    assert plan.total_bytes == sum((root / f).stat().st_size for f in plan.files)


def test_every_git_spelling_is_left_out(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "1"})
    for rel in (".GIT/config", "sub/.Git/config", "sub/.GIT/hooks/pre-commit"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("planted")
    plan = plan_copy(root, CopySettings())
    assert not any(has_git_component(f) for f in plan.files)
    assert "a.txt" in plan.files


def test_symlinked_git_dir_target_inside_workspace_is_left_out(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "1"})
    data = root / ".git-data"
    os.rename(root / ".git", data)
    try:
        os.symlink(data, root / ".git", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlink support")
    plan = plan_copy(root, CopySettings())
    assert plan.files == ["a.txt"]


def test_symlinks_and_bad_names_are_skipped_with_a_note(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "1"})
    (root / "CON.txt").write_text("x")
    try:
        os.symlink(root / "a.txt", root / "link.txt")
    except (OSError, NotImplementedError):
        link = False
    else:
        link = True
    plan = plan_copy(root, CopySettings())
    assert "CON.txt" not in plan.files and "link.txt" not in plan.files
    assert any("reserved" in n for n in plan.notes)
    if link:
        assert any("not a regular file" in n for n in plan.notes)


def test_not_a_repo_uses_a_walk_with_the_skip_list(tmp_path):
    root = tmp_path / "plain"
    for rel in ("a.txt", "src/b.py", "node_modules/x/y.js", "__pycache__/z.pyc", ".venv/lib/q.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x")
    assert plan_copy(root, CopySettings()).files == ["a.txt", "src/b.py"]


def test_too_many_files_refuses_with_the_numbers_and_the_key(tmp_path):
    root = _repo(tmp_path / "r", {f"f{i}.txt": "x" for i in range(5)})
    with pytest.raises(CopyError) as err:
        plan_copy(root, CopySettings(max_files=3))
    assert "5 files" in str(err.value) and "limit is 3" in str(err.value) and "copy_max_files" in str(err.value)


def test_too_many_bytes_refuses(tmp_path):
    root = _repo(tmp_path / "r", {"big.bin": "x" * 100})
    with pytest.raises(CopyError) as err:
        plan_copy(root, CopySettings(max_bytes=50))
    assert "copy_max_bytes" in str(err.value)


def test_tar_stream_carries_files_as_uid_1000_and_fills_the_baseline(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "hello", "d/b.txt": "world"})
    plan = plan_copy(root, CopySettings())
    buf = io.BytesIO()
    baseline = {}
    write_copy_tar(root, plan, buf, baseline, timeout=30)
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar:
        members = {m.name: m for m in tar.getmembers()}
        assert sorted(members) == ["a.txt", "d/b.txt"]
        assert all(m.uid == 1000 and m.gid == 1000 and m.isreg() for m in members.values())
        assert tar.extractfile("a.txt").read() == b"hello"
    assert baseline["a.txt"].sha256 == hashlib.sha256(b"hello").hexdigest()
    assert baseline["a.txt"].size == 5
    assert baseline["a.txt"].mtime_ns == (root / "a.txt").stat().st_mtime_ns


def test_copy_timeout_stops_the_tar(tmp_path):
    root = _repo(tmp_path / "r", {"a.txt": "1"})
    plan = plan_copy(root, CopySettings())
    with pytest.raises(CopyError) as err:
        write_copy_tar(root, plan, io.BytesIO(), {}, timeout=-1)
    assert "copy_timeout" in str(err.value)


def test_settings_from_config_section():
    s = CopySettings.from_config({"copy_max_files": "7", "sync_max_file_bytes": 10, "sync": "manual"})
    assert (s.max_files, s.sync_max_file_bytes, s.sync_mode) == (7, 10, "manual")
    d = CopySettings()
    assert (d.max_files, d.max_bytes, d.timeout, d.sync_max_file_bytes) == (50_000, 1 << 30, 120.0, 4 << 20)


# --- volume helpers (engine calls faked) ---

class _Done:
    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_sweep_removes_only_volumes_of_dead_processes(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        if argv[1:3] == ["volume", "ls"]:
            return _Done(out="rex-copy-111-1\nrex-copy-222-1\nsomething-else\n")
        return _Done()

    monkeypatch.setattr(copyvol.subprocess, "run", fake_run)
    removed = copyvol.sweep_stale("eng", is_alive=lambda pid: pid == 222)
    assert removed == ["rex-copy-111-1"]
    assert ["eng", "volume", "rm", "-f", "rex-copy-111-1"] in calls
    assert not any("rex-copy-222-1" in a for a in calls if "rm" in a)


def test_sweep_survives_a_missing_engine(monkeypatch):
    def boom(argv, **kw):
        raise OSError("no engine")
    monkeypatch.setattr(copyvol.subprocess, "run", boom)
    assert copyvol.sweep_stale("eng") == []


def test_create_volume_failure_says_why(monkeypatch):
    monkeypatch.setattr(copyvol.subprocess, "run", lambda argv, **kw: _Done(1, "", "no space"))
    with pytest.raises(CopyError) as err:
        copyvol.create_volume("eng", "rex-copy-1-1")
    assert "no space" in str(err.value)


def test_create_volume_labels_it(monkeypatch):
    seen = []
    monkeypatch.setattr(copyvol.subprocess, "run", lambda argv, **kw: seen.append(argv) or _Done())
    copyvol.create_volume("eng", "rex-copy-1-1")
    assert seen == [["eng", "volume", "create", "--label", "ai-rex.copy=1", "rex-copy-1-1"]]


def test_fill_command_runs_tar_as_uid_1000_without_network_and_without_host_mounts():
    cmd = copyvol._fill_command("eng", "img", "vol")
    assert cmd[cmd.index("--user") + 1] == "1000:1000"
    assert cmd[cmd.index("--network") + 1] == "none"
    assert cmd[cmd.index("--entrypoint") + 1] == "tar"
    assert [a for a in cmd if a == "-v"] == ["-v"] and "vol:/workspace:rw" in cmd


def test_pid_alive_for_this_process_and_a_dead_one():
    assert copyvol.pid_alive(os.getpid())
    assert not copyvol.pid_alive(0)


def test_volume_name_has_the_pid():
    assert copyvol.volume_name(42, 3) == "rex-copy-42-3"


def test_sweep_also_removes_the_state_volume_of_a_dead_process(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        if argv[1:3] == ["volume", "ls"]:
            return _Done(out="rex-copy-111-1\nrex-copy-111-1-state\nrex-copy-222-1-state\n")
        return _Done()

    monkeypatch.setattr(copyvol.subprocess, "run", fake_run)
    assert copyvol.sweep_stale("eng", is_alive=lambda pid: pid == 222) == ["rex-copy-111-1", "rex-copy-111-1-state"]
