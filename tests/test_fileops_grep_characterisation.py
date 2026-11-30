# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of the local ``fileops`` grep (cleanup plan step 11, written before ``_exec_local`` was split):
include / exclude patterns, a single file, the 200-match limit, the 300-character line cut, unknown operations."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_runtime_rex.core.tools.fileops import FileOpsTool


@pytest.fixture
def tool(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.chdir(ws)
    (ws / "a.py").write_text("x = 1\nhello\n", encoding="utf-8")
    (ws / "b.txt").write_text("hello b\n" + "hello " + "y" * 400 + "\n", encoding="utf-8")
    (ws / "sub").mkdir()
    (ws / "sub" / "c.py").write_text("say hello\n", encoding="utf-8")
    return FileOpsTool()


def _grep(tool, **kw):
    return tool._exec_local("grep", **kw)["matches"]


def test_grep_filters_and_single_file(tool):
    all_hits = sorted((m["path"].replace("\\", "/"), m["line"]) for m in _grep(tool, pattern="hello"))
    assert all_hits == [("a.py", 2), ("b.txt", 1), ("b.txt", 2), ("sub/c.py", 1)]
    assert sorted(m["path"].replace("\\", "/") for m in _grep(tool, pattern="hello", include="*.py")) == [
        "a.py", "sub/c.py"]
    assert [m["path"] for m in _grep(tool, pattern="hello", exclude="*.py")] == ["b.txt", "b.txt"]
    assert _grep(tool, pattern="hel+o", path="a.py") == [{"path": "a.py", "line": 2, "text": "hello"}]
    long = [m for m in _grep(tool, pattern="y{10}")]
    assert len(long) == 1 and len(long[0]["text"]) == 300
    assert _grep(tool, pattern="nothing here") == []


def test_grep_stops_at_200_matches(tool, tmp_path):
    (tmp_path / "ws" / "many.log").write_text("m\n" * 250, encoding="utf-8")
    hits = _grep(tool, pattern="^m$", include="*.log")
    assert len(hits) == 200 and hits[-1]["line"] == 200


def test_unknown_operation_and_bad_regex(tool):
    with pytest.raises(ValueError, match="Unknown operation: nope"):
        tool._exec_local("nope")
    with pytest.raises(Exception):
        tool._exec_local("grep", pattern="(")
    with pytest.raises(KeyError):
        tool._exec_local("read")


def test_grep_refuses_catastrophic_and_oversized_patterns(tool):
    """Review 2026-11-30 #7: (a+)+$ on a long line must be refused up front, not hang the host."""
    import time
    (Path.cwd() / "big.txt").write_text("a" * 40 + "b\n", encoding="utf-8")
    for bad in ("(a+)+$", "(a*)*b", "(a|aa)+$", "x" * 600):
        t0 = time.monotonic()
        with pytest.raises(ValueError):
            _grep(tool, pattern=bad, path=".")
        assert time.monotonic() - t0 < 5, bad
    assert _grep(tool, pattern="a+b", path=".")[0]["path"] == "big.txt"


def test_grep_stopped_by_deadline_says_partial(tool, monkeypatch):
    from ai_runtime_rex.core.tools import fileops
    monkeypatch.setattr(fileops, "DEADLINE_SECONDS", -1.0)
    out = tool._exec_local("grep", pattern="hello")
    assert out["partial"] is True and "partial" in out["note"]
    monkeypatch.setattr(fileops, "DEADLINE_SECONDS", 30.0)
    assert "partial" not in tool._exec_local("grep", pattern="hello")
