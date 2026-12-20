# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Stopping a rex child (review M-c, M-d): grandchildren die too, and stop() never hangs."""
import json
import os
import sys
import threading
import time

from ai_runtime_rex.web import rexproc
from ai_runtime_rex.web.rexproc import RexProcess

NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# A child that starts a sleeping grandchild (no window), reports its pid, and exits on "bye".
SPAWNER = (
    "import json, subprocess, sys\n"
    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], creationflags=%d)\n"
    "print(json.dumps({'type': 'pid', 'pid': g.pid}), flush=True)\n"
    "for line in sys.stdin:\n"
    "    if 'bye' in line:\n"
    "        sys.exit(0)\n" % NO_WINDOW
)


def alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        try:
            k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a zombie of ours counts as gone
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


class Watch:
    """Watches one process by a handle taken while it runs (Windows), so a reused pid cannot look alive later;
    POSIX: by pid (alive() above)."""

    def __init__(self, pid: int) -> None:
        self.pid, self.handle = pid, None
        if os.name == "nt":
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            self.handle = k32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFO

    def gone(self, timeout: float) -> bool:
        if self.handle is None:
            return _wait_gone(self.pid, timeout)
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.WaitForSingleObject.restype = ctypes.c_ulong
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(self.handle), int(timeout * 1000)) == 0
        finally:
            k32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None


def _wait_gone(pid: int, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while alive(pid) and time.monotonic() < end:
        time.sleep(0.05)
    return not alive(pid)


def test_stop_ends_the_grandchild_too():
    got = {}
    ready = threading.Event()

    def on_event(e):
        if e.get("type") == "pid":
            got["pid"] = e["pid"]
            ready.set()
    rex = RexProcess([sys.executable, "-c", SPAWNER], dict(os.environ), os.getcwd(), on_event)
    assert ready.wait(30)
    grandchild = Watch(got["pid"])
    assert alive(got["pid"])
    rex.stop(grace=1.0)
    assert not rex.running
    assert grandchild.gone(10), "the grandchild survived stop()"


def test_stop_never_hangs_on_a_child_that_never_reads_stdin():
    rex = RexProcess([sys.executable, "-c", "import time; time.sleep(120)"], dict(os.environ), os.getcwd(),
                     lambda e: None)
    big = {"type": "chat", "text": "x" * (8 * 1024 * 1024)}   # far more than a pipe buffer: send() blocks
    threading.Thread(target=rex.send, args=(big,), daemon=True).start()
    time.sleep(0.5)
    t0 = time.monotonic()
    rex.stop(grace=0.5)
    assert time.monotonic() - t0 < 8
    assert not rex.running


def test_every_child_gets_its_own_job_on_windows():
    if os.name != "nt":
        return
    a = RexProcess([sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ), os.getcwd(), lambda e: 0)
    b = RexProcess([sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ), os.getcwd(), lambda e: 0)
    try:
        assert a._job and b._job and a._job != b._job
    finally:
        a.stop(grace=0.1)
        b.stop(grace=0.1)


def test_no_window_flag_at_every_process_start(monkeypatch, tmp_path):
    """Review M-e: the real call sites pass CREATE_NO_WINDOW (Popen of the child, taskkill, the renderer)."""
    seen = []

    class FakeProc:
        pid, _handle, returncode = 1, 0, 0  # pid 1 = init on POSIX: _kill_tree must refuse it (it once crashed WSL)
        stdin = stdout = stderr = None

        def poll(self):
            return None

        def kill(self):
            pass

    def fake_popen(argv, **kw):
        seen.append(("Popen", kw.get("creationflags", 0)))
        raise OSError(2, "stop here")

    def fake_run(argv, **kw):
        seen.append(("run", kw.get("creationflags", 0)))
        raise OSError(2, "stop here")
    monkeypatch.setattr(rexproc.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(rexproc.subprocess, "run", fake_run)
    try:
        RexProcess([sys.executable], {}, str(tmp_path), lambda e: None)
    except rexproc.RexError:
        pass
    rexproc._kill_tree(FakeProc())
    from ai_runtime_rex.web import render
    monkeypatch.setattr(render.subprocess, "run", fake_run)
    try:
        render.Renderer(sys.executable).render("graph TD; A-->B")
    except render.RenderError:
        pass
    if os.name == "nt":
        assert [k for k, _ in seen] == ["Popen", "run", "run"]
        assert all(flags & 0x08000000 for _, flags in seen), seen
    else:
        assert [k for k, _ in seen][:1] == ["Popen"]


def test_a_failing_job_creation_falls_back_to_the_shared_job(monkeypatch):
    """Recheck item 3: an error while creating the child's job must not leave the started child without a job."""
    if os.name != "nt":
        return
    calls = []

    real_new, real_assign = rexproc.new_job, rexproc.assign_job
    first = []

    def broken():   # the child's own job fails; the shared job (created next) works
        if not first:
            first.append(1)
            raise OSError(5, "access denied")
        return real_new()
    monkeypatch.setattr(rexproc, "new_job", broken)
    monkeypatch.setattr(rexproc, "assign_job", lambda proc, job=None: calls.append(job) or real_assign(proc, job))
    rex = RexProcess([sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ), os.getcwd(), lambda e: 0)
    try:
        assert rex._job is None and calls == [None]       # the shared job
    finally:
        rex.stop(grace=0.1)
    assert not rex.running


def test_the_child_joins_its_job_before_it_runs(monkeypatch):
    """Round 5 (full-run failure): a child that starts its own child at once (a venv python.exe launcher does)
    could do so before AssignProcessToJobObject, and that process escaped the job. The child now starts suspended
    and is resumed only after it joined its job."""
    if os.name != "nt":
        return
    order = []
    real_popen, real_assign, real_resume = rexproc.subprocess.Popen, rexproc.assign_job, rexproc.resume_process

    def popen(argv, **kw):
        order.append(("popen", bool(kw.get("creationflags", 0) & 0x4)))
        return real_popen(argv, **kw)
    monkeypatch.setattr(rexproc.subprocess, "Popen", popen)
    monkeypatch.setattr(rexproc, "assign_job", lambda proc, job=None: order.append(("assign",)) or real_assign(proc, job))
    monkeypatch.setattr(rexproc, "resume_process", lambda proc: order.append(("resume",)) or real_resume(proc))
    got = threading.Event()
    rex = RexProcess([sys.executable, "-c", "print('{\"type\": \"up\"}', flush=True); import time; time.sleep(30)"],
                     dict(os.environ), os.getcwd(), lambda e: e.get("type") == "up" and got.set())
    try:
        assert got.wait(30)                                    # it really runs after the resume
        assert order[0] == ("popen", True) and order.index(("assign",)) < order.index(("resume",))
    finally:
        rex.stop(grace=0.1)
