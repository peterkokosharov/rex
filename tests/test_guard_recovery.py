# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Docker guard mode regressions seen on Linux Mint (ai-rex REPL, guard tools):

1. "ai-rex does not see git": the guard image had no git, and the model was not told that its commands run
   in a Linux container (not on the host).
2. "after Ctrl+C every bash command gives Broken pipe": the terminal's SIGINT reached the `docker run -i`
   child (same process group), the guard died, and the client kept writing to the dead pipe.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ai_runtime_rex.core.guard import GuardClient
from ai_runtime_rex.core.procutil import popen_group_kwargs
from ai_runtime_rex.core.tools.bash import BashTool, run_tree

ROOT = Path(__file__).resolve().parent.parent

FAKE_GUARD = textwrap.dedent("""
    import json, sys, time
    for line in sys.stdin:
        req = json.loads(line)
        m, p = req["method"], req.get("params") or {}
        if m == "slow":
            time.sleep(p.get("sleep", 30))
            result = {"slow": True}
        elif m == "bash.exec":
            if p["command"] == "sleep":
                time.sleep(30)
            result = {"exit_code": 0, "stdout": "ran " + p["command"] + "\\n", "stderr": ""}
        else:
            result = {"ok": True, "files": []}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}) + "\\n")
        sys.stdout.flush()
""")


class _Config:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)


def _fake_client(tmp_path) -> GuardClient:
    script = tmp_path / "fake_guard.py"
    script.write_text(FAKE_GUARD, encoding="utf-8")
    client = GuardClient(image="fake", workspace=tmp_path)
    client._command = lambda: [sys.executable, "-I", str(script)]  # instead of `docker run ...`
    client._docker_rm = lambda name: None
    return client


@pytest.fixture
def fake(tmp_path):
    client = _fake_client(tmp_path)
    yield client
    client.stop()


# ---------------------------------------------------------------- bug 2: Ctrl+C -> Broken pipe

def test_guard_runs_in_its_own_process_group(tmp_path):
    """The terminal sends SIGINT to the foreground group: the guard must not be in it."""
    client = GuardClient(image="x:latest", workspace=tmp_path)
    proc = MagicMock()
    proc.poll.return_value = None
    with patch.object(client, "_resolve_image", return_value="x:latest"), \
            patch("subprocess.Popen", return_value=proc) as popen, patch.object(client, "_wait_ready"), \
            patch("ai_runtime_rex.core.guard.unsupported_repo_reason", return_value=None):
        client.start()
    kwargs = popen.call_args.kwargs
    for key, value in popen_group_kwargs().items():
        assert kwargs.get(key) == value, (key, kwargs)


def test_dead_guard_is_restarted_on_the_next_call(fake):
    assert fake.bash_exec("echo 1")["stdout"] == "ran echo 1\n"
    first = fake._proc
    first.kill()  # what the old Ctrl+C did to `docker run -i`
    first.wait(5)
    res = fake.bash_exec("echo 2")
    assert res["stdout"] == "ran echo 2\n"
    assert fake._proc is not first


def test_broken_pipe_on_write_restarts_and_retries(fake):
    fake.bash_exec("echo 1")
    stale = SimpleNamespace(stdin=SimpleNamespace(write=_raise_epipe, flush=lambda: None),
                            poll=lambda: None, stdout=None)
    old = fake._proc
    fake._proc = stale  # exited, but poll() did not notice yet: the write fails with EPIPE
    try:
        res = fake.bash_exec("echo 3")
    finally:
        old.kill()
        old.wait(5)
    assert res["stdout"] == "ran echo 3\n"


def _raise_epipe(_text):
    raise BrokenPipeError(32, "Broken pipe")


def test_cancel_stops_the_running_call_and_the_next_call_works(fake):
    fake.bash_exec("echo 1")
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(InterruptedError):
        fake._send_request("slow", {"sleep": 30}, timeout=60, cancel=cancel)
    assert time.monotonic() - t0 < 10
    assert fake.bash_exec("echo after")["stdout"] == "ran echo after\n"


def test_bash_tool_guard_mode_interrupt_then_next_command(fake):
    tool = BashTool(_Config({"cli.unsafe_local_tools": False}))
    tool._guard = fake
    tool.cancel_event = threading.Event()
    threading.Timer(0.3, tool.cancel_event.set).start()
    res = tool.execute(command="sleep", description="long")
    assert res["exit_code"] == 130 and "[interrupted]" in res["stderr"]
    tool.cancel_event = threading.Event()  # the agent loop clears it for the next request
    res = tool.execute(command="echo ok", description="next")
    assert res == {"exit_code": 0, "stdout": "ran echo ok\n", "stderr": ""}


def test_pending_call_wakes_when_the_guard_dies(fake):
    fake.bash_exec("echo 1")
    proc = fake._proc
    threading.Timer(0.3, proc.kill).start()
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="exited"):
        fake._send_request("slow", {"sleep": 30}, timeout=60)
    assert time.monotonic() - t0 < 10


def test_local_run_tree_interrupt_then_next_command(tmp_path):
    """Local mode: an interrupted command leaves nothing behind that breaks the next one."""
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    code, _, _, ended = run_tree([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path,
                                 env=dict(os.environ), timeout=60, cancel=cancel)
    assert (code, ended) == (130, "interrupted")
    code, out, err, ended = run_tree([sys.executable, "-c", "print('next')"], cwd=tmp_path,
                                     env=dict(os.environ), timeout=30, cancel=threading.Event())
    assert (code, out.strip(), ended) == (0, "next", False), err


# ---------------------------------------------------------------- bug 1: git not seen

def test_guard_image_has_git():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    install = text.split("apt-get install", 1)[1].split("rm -rf", 1)[0]
    assert " git" in install.replace("\\", " ").replace("\n", " ")
    assert "safe.directory" in text  # the mounted workspace belongs to the host user


def test_guard_mode_tells_the_model_where_commands_run():
    tool = BashTool(_Config({"cli.unsafe_local_tools": False}))
    note = tool.shell_note()
    assert "Docker guard" in note and "Linux" in note and "/workspace" in note
    assert note.splitlines()[0] in tool.description


def test_local_mode_note_is_the_local_shell():
    tool = BashTool(_Config({"cli.unsafe_local_tools": True}))
    if tool.shell is None:
        pytest.skip("no local shell")
    assert tool.shell_note() == tool.shell.note()


def test_agent_shell_line_uses_the_guard_note():
    from ai_runtime_rex.core.agent.loop import AgentLoop
    loop = AgentLoop.__new__(AgentLoop)
    loop.tools = {"bash": BashTool(_Config({"cli.unsafe_local_tools": False}))}
    line = loop._shell_line()
    assert line.startswith("Shell: ") and "Docker guard" in line


def test_git_tool_names_the_stale_guard_image():
    from ai_runtime_rex.core.tools.git import GitTool
    tool = GitTool(_Config({"cli.unsafe_local_tools": False, "docker_guard.mode": "mount"}))
    guard = MagicMock()
    guard.git_status.side_effect = RuntimeError(
        "Guard error: Git status failed: [Errno 2] No such file or directory: 'git'")
    tool._guard = guard
    with pytest.raises(RuntimeError, match="docker build"):
        tool.execute(operation="status")


def test_guard_entrypoint_exits_on_sigterm():
    """PID 1 in a container ignores SIGTERM without a handler: stop() would hang until kill."""
    text = (ROOT / "guard" / "entrypoint.py").read_text(encoding="utf-8")
    assert "SIGTERM" in text
