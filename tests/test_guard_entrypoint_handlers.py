# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of every JSON-RPC method of the guard entrypoint (cleanup plan step 11, written before
``create_server`` was split): results and error codes over ``handle_request``, on a temporary workspace."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ENTRY = Path(__file__).resolve().parent.parent / "guard" / "entrypoint.py"


@pytest.fixture(scope="module")
def entry():
    sys.path.insert(0, str(ENTRY.parent.parent / "vendor"))
    spec = importlib.util.spec_from_file_location("guard_entrypoint_handlers_under_test", ENTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def ws(tmp_path):
    workspace = tmp_path / "ws"  # tmp_path itself holds the test HOME
    workspace.mkdir()
    return workspace


@pytest.fixture()
def call(entry, ws):
    server = entry.create_server(ws)

    def run(method, **params):
        return json.loads(server.handle_request(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                            "params": params})))
    return run


def test_registered_methods(entry, tmp_path):
    assert sorted(entry.create_server(tmp_path)._methods) == sorted([
        "bash.exec", "fs.read", "fs.write", "fs.edit", "fs.list", "fs.glob", "fs.grep", "net.fetch",
        "git.status", "git.diff", "git.add", "git.commit", "git.log", "git.branch", "git.checkout"])


def test_bash_exec(call, ws):
    (ws / "sub").mkdir()
    r = call("bash.exec", command="echo hi", cwd="sub")["result"]
    assert r["exit_code"] == 0 and r["stdout"].strip() == "hi"
    assert call("bash.exec", command="exit 3")["result"]["exit_code"] == 3
    assert call("bash.exec", command="echo x", cwd="..")["error"]["code"] == -32001


def test_bash_exec_env_and_timeout(call):
    cmd = "echo %GUARD_T%" if os.name == "nt" else "echo $GUARD_T"
    assert call("bash.exec", command=cmd, env={"GUARD_T": "val"})["result"]["stdout"].strip() == "val"
    slow = f'"{sys.executable}" -c "import time; time.sleep(5)"'
    r = call("bash.exec", command=slow, timeout=0.5)["result"]
    assert r["exit_code"] == -1 and r["stderr"] == "Timeout after 0.5s"


def test_fs_read_write_edit(call, ws):
    assert call("fs.write", path="d/a.txt", content="one two two")["result"] == {"ok": True}
    assert (ws / "d" / "a.txt").read_text(encoding="utf-8") == "one two two"
    assert call("fs.read", path="d/a.txt")["result"] == {"content": "one two two"}
    assert call("fs.read", path="nope.txt")["error"] == {"code": -32003, "message": "File not found: nope.txt"}
    assert call("fs.read", path="d")["error"]["code"] == -32004
    assert call("fs.read", path="../x")["error"]["code"] == -32001
    assert call("fs.edit", path="d/a.txt", old_str="zzz", new_str="q")["error"] == {
        "code": -32006, "message": "old_str not found in file"}
    assert call("fs.edit", path="d/a.txt", old_str="two", new_str="q")["error"]["code"] == -32007
    assert call("fs.edit", path="d/a.txt", old_str="one", new_str="1")["result"] == {"ok": True}
    assert call("fs.edit", path="d/a.txt", old_str="two", new_str="2", replace_all=True)["result"] == {"ok": True}
    assert call("fs.read", path="d/a.txt")["result"]["content"] == "1 2 2"
    assert call("fs.edit", path="missing.txt", old_str="a", new_str="b")["error"]["code"] == -32008
    assert call("fs.write", path="d", content="x")["error"]["code"] == -32005


def test_fs_list_glob_grep(call, ws):
    (ws / "a").mkdir()
    (ws / "a" / "x.py").write_text("hello\nworld hello\n", encoding="utf-8")
    (ws / "b.txt").write_text("hello there\n", encoding="utf-8")
    assert sorted(call("fs.list")["result"]["files"]) == ["a", "b.txt"]
    assert sorted(call("fs.list", recursive=True)["result"]["files"]) == [str(Path("a") / "x.py"), "b.txt"]
    assert call("fs.list", path="nope")["error"]["code"] == -32009
    assert call("fs.glob", pattern="*.txt")["result"] == {"matches": ["b.txt"]}
    assert call("fs.glob", pattern="**/*.py")["result"] == {"matches": [str(Path("a") / "x.py")]}
    got = call("fs.grep", pattern="hello")["result"]["matches"]
    assert sorted((m["file"], m["line"], m["content"]) for m in got) == [
        (str(Path("a") / "x.py"), 1, "hello"), (str(Path("a") / "x.py"), 2, "world hello"),
        ("b.txt", 1, "hello there")]
    assert [m["file"] for m in call("fs.grep", pattern="hello", include="*.txt")["result"]["matches"]] == ["b.txt"]
    assert {m["file"] for m in call("fs.grep", pattern="hello", exclude="*.txt")["result"]["matches"]} == {
        str(Path("a") / "x.py")}
    assert call("fs.grep", pattern="(")["error"]["code"] == -32011


def test_net_fetch_denied_without_allow_list(call, monkeypatch):
    monkeypatch.delenv("GUARD_ALLOWED_DOMAINS", raising=False)
    assert call("net.fetch", url="https://example.com")["error"] == {
        "code": -32012, "message": "Network access denied for: https://example.com"}


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_methods(call, ws):
    env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=ws, check=True, env={**os.environ, **env})
    for key, value in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "config", key, value], cwd=ws, check=True)
    (ws / "f.txt").write_text("1\n", encoding="utf-8")
    assert "?? f.txt" in call("git.status")["result"]["stdout"]
    assert call("git.add", files=["f.txt"])["result"]["exit_code"] == 0
    assert "+1" in call("git.diff", staged=True)["result"]["stdout"]
    assert "+1" in call("git.diff", staged=True, files=["f.txt"])["result"]["stdout"]
    assert call("git.commit", message="first", author="A <a@example.com>")["result"]["exit_code"] == 0
    assert call("git.log")["result"]["stdout"].strip().endswith("first")
    assert "Author" in call("git.log", oneline=False, max_count=1)["result"]["stdout"]
    (ws / "f.txt").write_text("2\n", encoding="utf-8")
    assert "+2" in call("git.diff")["result"]["stdout"]
    assert call("git.checkout", branch="topic", create=True)["result"]["exit_code"] == 0
    assert "* topic" in call("git.branch")["result"]["stdout"]
    assert "main" in call("git.branch", all_branches=True)["result"]["stdout"]
    assert call("git.checkout", branch="no-such-branch")["result"]["exit_code"] != 0
    assert call("git.status", cwd="..")["error"]["code"] == -32001
