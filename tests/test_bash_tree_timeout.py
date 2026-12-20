# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""The bash tool's timeout ends the whole process tree, not only the shell."""
from __future__ import annotations

import sys
import time

import pytest

from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.tools.bash import BashTool, find_bash

LOCAL = Config({"cli": {"unsafe_local_tools": True}})

pytestmark = pytest.mark.skipif(find_bash() is None, reason="no bash")


# The timeout clock starts when the shell process starts, and Git Bash alone takes 1.4-4.7 s to start on this
# machine when idle (measured 2026-11-29; up to 25 s under load, see the GUI-child test below). A 2 s timeout
# killed bash before it reached `echo before`. The timeout must leave room for start-up; the children sleep far
# longer than timeout + drain, so a tool that waited for them would still fail the time bound.
START_ROOM = 30


def test_timeout_returns_on_time_with_background_children(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    started = time.monotonic()
    out = BashTool(LOCAL).execute(command="echo before; sleep 300 & sleep 300", description="t",
                                  timeout=START_ROOM)
    elapsed = time.monotonic() - started
    assert out["exit_code"] == 124 and f"Timeout after {START_ROOM}s" in out["stderr"]
    assert elapsed < START_ROOM + 10, elapsed  # kill + at most 5 s pipe drain, not the children's 300 s
    assert "before" in out["stdout"]


def test_timeout_kills_background_children(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = BashTool(LOCAL).execute(command="(sleep 4; echo late > late.txt) & sleep 15", description="t",
                                  timeout=1)
    assert out["exit_code"] == 124
    time.sleep(6)
    assert not (tmp_path / "late.txt").exists(), "an orphaned child kept running after the timeout"


def test_normal_command_still_works(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = BashTool(LOCAL).execute(command="echo out; echo err >&2; exit 3", description="t", timeout=20)
    assert {k: out[k] for k in ("exit_code", "stdout", "stderr")} == {"exit_code": 3, "stdout": "out\n",
                                                                        "stderr": "err\n"}
    assert out["shell"]


def test_detached_background_job_survives_a_normal_finish(tmp_path, monkeypatch):
    """Only a timeout ends the tree: a server started with its output redirected keeps running."""
    monkeypatch.chdir(tmp_path)
    started = time.monotonic()
    out = BashTool(LOCAL).execute(command="(sleep 2; echo x > alive.txt) >/dev/null 2>&1 &", description="t",
                                  timeout=20)
    assert out["exit_code"] == 0 and time.monotonic() - started < 10
    deadline = time.monotonic() + 15
    while not (tmp_path / "alive.txt").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert (tmp_path / "alive.txt").exists()


def _py() -> str:
    return sys.executable.replace("\\", "/")


def test_launched_gui_like_child_does_not_block_the_tool(tmp_path, monkeypatch):
    """A launcher (cmd /c start msedge ..., xdg-open, open) leaves a long-lived child that inherited the
    output pipes. The tool must return when the command itself is done, and must not kill that child.

    No absolute time bound: bash start-up alone takes 3-25 s on a loaded Windows machine. Instead the child
    waits for a release file that only the test creates AFTER the tool returned; a tool that waited for the pipes
    to close would run into its own timeout (exit code 124) and kill the child."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "child.py").write_text(
        "import pathlib, time\n"
        "end = time.monotonic() + 120\n"
        "while not pathlib.Path('release.txt').exists() and time.monotonic() < end:\n"
        "    time.sleep(0.1)\n"
        "pathlib.Path('alive2.txt').write_text('x')\ntime.sleep(20)\n")
    (tmp_path / "launcher.py").write_text(
        "import subprocess, sys\nsubprocess.Popen([sys.executable, 'child.py'], close_fds=False)\n")
    cmd = f'"{_py()}" launcher.py; echo launched'
    out = BashTool(LOCAL).execute(command=cmd, description="t", timeout=90)
    assert out["exit_code"] == 0 and "launched" in out["stdout"], out
    assert not (tmp_path / "alive2.txt").exists()  # the child is still waiting: the tool did not wait for it
    (tmp_path / "release.txt").write_text("go")
    deadline = time.monotonic() + 30
    while not (tmp_path / "alive2.txt").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert (tmp_path / "alive2.txt").exists(), "the launched child was killed"
