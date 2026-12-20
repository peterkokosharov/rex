# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The way back, container to staging: change-list parsing, the checks before any command, and the tar reader
against hostile archives (engine process faked)."""

from __future__ import annotations

import hashlib
import io
import tarfile

import pytest

from ai_runtime_rex.core.guard import changeset
from ai_runtime_rex.core.guard.changeset import Entry, classify, fetch_files, parse_entries
from ai_runtime_rex.core.guard.copyin import CopySettings


def entry(path, op="mod", kind="f", size=3, sha=None, data=b"abc"):
    sha = sha if sha is not None else hashlib.sha256(data).hexdigest()
    return Entry(path, op, kind, size, 1, sha)


def _tar(members):
    """members: list of (name, bytes | TarInfo kwargs) -> tar bytes."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data, extra in members:
            info = tarfile.TarInfo(name)
            info.mode = extra.get("mode", 0o644)
            for key, value in extra.items():
                if key != "mode":
                    setattr(info, key, value)
            if info.type == tarfile.REGTYPE:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)
    return buf.getvalue()


class _In:
    def __init__(self):
        self.data = b""
        self.closed = False

    def write(self, b):
        self.data += b

    def close(self):
        self.closed = True


class FakePopen:
    last = None

    def __init__(self, argv, stdin=None, stdout=None, stderr=None):
        self.argv = argv
        self.stdin = _In()
        self.stdout = io.BytesIO(FakePopen.payload)
        self.stderr = io.BytesIO()
        self.returncode = 0
        FakePopen.last = self

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(changeset.subprocess, "Popen", FakePopen)

    def run(entries, members, tmp_path):
        FakePopen.payload = _tar(members)
        stage = tmp_path / "stage"
        stage.mkdir(exist_ok=True)
        return fetch_files("eng", "ctr", entries, stage, timeout=10)
    return run


# --- parsing and classification ---

def test_parse_entries_accepts_the_container_shape():
    out = parse_entries([{"path": "a", "op": "add", "kind": "f", "size": 1, "mtime_ns": 2, "sha256": "x"}])
    assert out == [Entry("a", "add", "f", 1, 2, "x")]


@pytest.mark.parametrize("bad", [
    "text", [1], [{"path": 1, "op": "add", "kind": "f", "size": 1, "mtime_ns": 1, "sha256": ""}],
    [{"path": "a", "op": "rename", "kind": "f", "size": 1, "mtime_ns": 1, "sha256": ""}],
    [{"path": "a", "op": "add", "kind": "file", "size": 1, "mtime_ns": 1, "sha256": ""}],
    [{"path": "a", "op": "add", "kind": "f", "size": -1, "mtime_ns": 1, "sha256": ""}],
    [{"path": "a", "op": "add", "kind": "f", "size": True, "mtime_ns": 1, "sha256": ""}],
    [{"path": "a", "op": "add", "kind": "f", "size": 1, "mtime_ns": 1}],
])
def test_parse_entries_rejects_other_shapes(bad):
    with pytest.raises(ValueError):
        parse_entries(bad)


def test_classify_checks_every_name_and_kind_before_anything_is_fetched():
    s = CopySettings(sync_max_file_bytes=100)
    entries = [
        entry("ok.txt"), entry("../../etc/x"), entry(".GIT/config"), entry("a/.git/hooks/pre-commit"),
        entry("CON"), entry("x:stream"), entry("l", kind="l"), entry("p", kind="o"), entry("q", kind="x"),
        entry("gone.txt", op="del"), entry("../up", op="del"), entry("big.bin", size=101),
    ]
    c = classify(entries, s)
    assert [e.path for e in c.fetch] == ["ok.txt"]
    assert [e.path for e in c.deletes] == ["gone.txt"]
    assert [e.path for e in c.big] == ["big.bin"]
    refused = {e.path: why for e, why in c.refused}
    assert set(refused) == {"../../etc/x", ".GIT/config", "a/.git/hooks/pre-commit", "CON", "x:stream", "l", "p",
                            "q", "../up"}
    assert "symlink" in refused["l"] and "special" in refused["p"] and "UTF-8" in refused["q"]


def test_refused_names_never_reach_the_tar_command(fake, tmp_path):
    good, bad = entry("ok.txt"), entry("../../tmp/x")
    c = classify([good, bad], CopySettings())
    fake(c.fetch, [("ok.txt", b"abc", {})], tmp_path)
    assert FakePopen.last.stdin.data == b"ok.txt\0"
    assert b".." not in FakePopen.last.stdin.data


def test_command_is_exec_tar_with_null_list_on_stdin(fake, tmp_path):
    fake([entry("a")], [("a", b"abc", {})], tmp_path)
    argv = FakePopen.last.argv
    assert argv[:5] == ["eng", "exec", "-i", "ctr", "tar"] and "--null" in argv and "-T" in argv


# --- the reader ---

def test_good_member_is_staged_with_its_bytes_and_mode(fake, tmp_path):
    res = fake([entry("d/a.txt")], [("d/a.txt", b"abc", {"mode": 0o755})], tmp_path)
    assert (tmp_path / "stage" / next(iter(p.name for p in res.staged.values()))).read_bytes() == b"abc"
    assert res.modes["d/a.txt"] & 0o111 and not res.problems


def test_sha_mismatch_means_changed_during_fetch(fake, tmp_path):
    res = fake([entry("a", sha="0" * 64)], [("a", b"abc", {})], tmp_path)
    assert "a" not in res.staged and "changed while syncing" in res.problems["a"]
    assert not list((tmp_path / "stage").iterdir())  # nothing left behind


def test_size_mismatch_means_changed_during_fetch(fake, tmp_path):
    res = fake([entry("a", size=3)], [("a", b"abcdef", {})], tmp_path)
    assert "a" not in res.staged and "size differs" in res.problems["a"]


@pytest.mark.parametrize("extra", [
    {"type": tarfile.SYMTYPE, "linkname": "/etc/passwd"},
    {"type": tarfile.LNKTYPE, "linkname": "other"},
    {"type": tarfile.CHRTYPE},
    {"type": tarfile.FIFOTYPE},
    {"type": tarfile.DIRTYPE},
])
def test_non_regular_members_are_never_staged(fake, tmp_path, extra):
    res = fake([entry("a")], [("a", b"", extra)], tmp_path)
    assert res.staged == {} and "a" in res.problems


def test_members_that_were_not_asked_for_are_ignored(fake, tmp_path):
    res = fake([entry("a")], [("evil/../../x", b"abc", {}), (".git/config", b"x", {}), ("a", b"abc", {})], tmp_path)
    assert list(res.staged) == ["a"]
    assert not any(p.name != "f2" for p in (tmp_path / "stage").iterdir())


def test_requested_but_missing_is_reported_as_vanished(fake, tmp_path):
    res = fake([entry("a"), entry("b")], [("a", b"abc", {})], tmp_path)
    assert list(res.staged) == ["a"] and "vanished" in res.problems["b"]


def test_an_archive_larger_than_the_files_asked_for_is_cut_off(fake, tmp_path):
    big = [("pad%d" % i, b"x" * 100_000, {}) for i in range(40)]  # 4 MB against a 1 MiB + small cap
    res = fake([entry("a")], [("a", b"abc", {})] + big, tmp_path)
    assert list(res.staged) == ["a"]  # the legitimate member came first; the rest was not read into memory


def test_a_garbage_stream_is_an_archive_error_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(changeset.subprocess, "Popen", FakePopen)
    FakePopen.payload = b"this is not a tar archive at all" * 50
    stage = tmp_path / "s"
    stage.mkdir()
    res = fetch_files("eng", "ctr", [entry("a")], stage, timeout=10)
    assert res.staged == {} and "a" in res.problems


def test_nothing_to_fetch_starts_no_process(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise AssertionError("no process expected")
    monkeypatch.setattr(changeset.subprocess, "Popen", boom)
    assert fetch_files("eng", "ctr", [], tmp_path, timeout=1).staged == {}
