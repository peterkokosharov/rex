# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""The rex child command line and environment (design section 3, F3, D5, R8)."""
import os
import subprocess
import sys

import pytest

from ai_runtime_rex.web import rexproc
from ai_runtime_rex.web.config import Config
from ai_runtime_rex.web.rexproc import Child, RexError, check_endpoint, python_exe
from ai_runtime_rex.web.rexproc import build_command as _build


def build_command(cfg, endpoint, model, workspace, environ=None, rex_root=None, session=None, continue_last=False):
    return _build(cfg, Child(workspace, endpoint, model, session, continue_last, rex_root), environ)

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _root(tmp_path):
    root = tmp_path / "rexroot"
    root.mkdir()
    return root


def test_command_line_and_environment(tmp_path):
    root = _root(tmp_path)
    cfg = Config(python=sys.executable)
    env = {"PATH": os.pathsep.join([".", "relative", str(tmp_path)]), "PYTHONPATH": "rel" + os.pathsep + "/x",
           "RUNTIME_LITELLM__BASE_URL": "http://old", "RUNTIME_LITELLM__API_KEY": "old"}
    argv, out, cwd = build_command(cfg, "http://gw:5000/", " m1 ", str(tmp_path), env, rex_root=str(root))
    assert argv == [sys.executable, "-m", "runtime", "--jsonl", "--cwd", str(tmp_path.resolve()),
                    "--allow-buffer", "1024", "--model", "m1", "--base-url", "http://gw:5000"]
    assert cwd == str(root)                                # the child starts in the rex folder, never the workspace
    assert "PYTHONPATH" not in out                         # the rex folder is found as the start folder
    assert not any(k.startswith("RUNTIME_LITELLM__") for k in out)  # old names (F3) are not passed on
    assert out["PATH"] == str(tmp_path)                    # relative PATH entries are dropped
    assert "PYTHONPATH" in env                             # the caller's mapping is not changed


def test_engine_settings_are_left_to_the_child(tmp_path):
    argv, out, _ = build_command(Config(python=sys.executable), "", "", str(tmp_path), {}, rex_root=str(_root(tmp_path)))
    assert "--model" not in argv and "--base-url" not in argv
    assert "AI_REX_LITELLM__API_KEY" not in out


def test_local_tools_and_session_flags(tmp_path):
    root = str(_root(tmp_path))
    argv, _, _ = build_command(Config(python=sys.executable, local_tools=True), "", "", str(tmp_path), {},
                               rex_root=root, session="abc")
    assert argv[-3:] == ["--local-tools", "--session", "abc"]
    argv, _, _ = build_command(Config(python=sys.executable), "", "", str(tmp_path), {}, rex_root=root,
                               continue_last=True)
    assert argv[-1] == "--continue" and "--local-tools" not in argv


@pytest.mark.parametrize("endpoint, env, want", [
    ("http://127.0.0.1:4000", {}, "local-no-key"),
    ("http://localhost:4000/v1", {}, "local-no-key"),
    ("http://[::1]:4000", {}, "local-no-key"),
    ("", {"AI_REX_BASE_URL": "http://127.0.0.1:4000"}, "local-no-key"),   # the child's own loopback endpoint
    ("https://api.example.com", {}, None),                       # remote: the engine's own error, no placeholder
    ("", {}, None),                                              # endpoint unknown here: no placeholder
    ("http://127.0.0.1:4000", {"AI_REX_API_KEY": "k"}, "k"),       # the documented name, passed on as the
    ("https://api.example.com", {"AI_REX_API_KEY": "k"}, "k"),     # name --jsonl reads (live-checked)
    ("http://127.0.0.1:4000", {"AI_REX_LITELLM__API_KEY": "k2"}, "k2"),   # never replaced
])
def test_key_rule(tmp_path, endpoint, env, want):
    """``--jsonl`` reads the key only from ``AI_REX_LITELLM__API_KEY`` (not ``AI_REX_API_KEY``): the child gets the
    user's key under that name, or the loopback placeholder (D5, F2)."""
    _, out, _ = build_command(Config(python=sys.executable), endpoint, "", str(tmp_path), env,
                              rex_root=str(_root(tmp_path)))
    assert out.get("AI_REX_LITELLM__API_KEY") == want


def test_base_url_variable_is_passed_on_under_the_jsonl_name(tmp_path):
    _, out, _ = build_command(Config(python=sys.executable), "", "", str(tmp_path),
                              {"AI_REX_BASE_URL": "http://gw:1"}, rex_root=str(_root(tmp_path)))
    assert out["AI_REX_LITELLM__BASE_URL"] == "http://gw:1"


def test_always_lasts_only_for_the_child(tmp_path):
    """Review M1 (b): the child never writes "always" rules to the workspace store."""
    _, out, _ = build_command(Config(python=sys.executable), "", "", str(tmp_path),
                              {"AI_REX_PERMISSIONS__PERSIST": "true"}, rex_root=str(_root(tmp_path)))
    assert out["AI_REX_PERMISSIONS__PERSIST"] == "false"


@pytest.mark.parametrize("endpoint", ["ftp://x", "http://", "localhost:5000", None, 5])
def test_bad_endpoint(endpoint):
    with pytest.raises(RexError):
        check_endpoint(endpoint)


def test_bad_inputs(tmp_path):
    cfg = Config(python=sys.executable)
    root = str(_root(tmp_path))
    for model, ws in (("m\x01m", str(tmp_path)), ("m", "relative/dir"), ("m", str(tmp_path / "missing")), ("m", "")):
        with pytest.raises(RexError):
            build_command(cfg, "http://x", model, ws, {}, rex_root=root)
    with pytest.raises(RexError):
        build_command(cfg, "http://x", "m", str(tmp_path), {}, rex_root=root, session="../x")


def test_default_rex_root_is_the_install_folder(tmp_path):
    from ai_runtime_rex.cli import paths
    _, _, cwd = build_command(Config(python=sys.executable), "", "", str(tmp_path), {})
    assert cwd == str(paths.install_dir())
    assert (paths.install_dir() / "runtime" / "__main__.py").is_file()


def test_python_lookup_never_uses_cwd(tmp_path, monkeypatch):
    assert python_exe("") == sys.executable
    with pytest.raises(RexError):
        python_exe("sub/python")
    monkeypatch.chdir(tmp_path)
    (tmp_path / ("python-web-test.exe" if os.name == "nt" else "python-web-test")).write_text("x")
    with pytest.raises(RexError):
        python_exe("python-web-test", {"PATH": "."})


def test_no_console_window_for_helpers():
    assert rexproc.NO_WINDOW == NO_WINDOW


def _sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                            creationflags=NO_WINDOW)


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_job_object_kills_the_process_when_closed():
    import ctypes
    import time
    job = rexproc.new_job()
    assert job
    p = _sleeper()
    try:
        if not rexproc.assign_job(p, job):
            pytest.skip("this process is itself in a job that forbids nesting")
        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))
        end = time.monotonic() + 10
        while p.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        assert p.poll() is not None
    finally:
        p.kill()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_kill_tree_kills_group_even_when_leader_is_gone():
    import time
    p = subprocess.Popen([sys.executable, "-c",
                          "import subprocess,sys;c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                          "print(c.pid,flush=True)"], stdout=subprocess.PIPE, start_new_session=True)
    child = int(p.stdout.readline())
    p.wait()
    rexproc._kill_tree(p)
    time.sleep(0.5)
    with pytest.raises(OSError):
        os.kill(child, 0)


def test_child_stderr_and_stray_stdout_are_masked():
    events = []
    done = __import__("threading").Event()

    def on_event(e):
        events.append(e)
        if e["type"] == "exit":
            done.set()
    code = "import sys; sys.stderr.write('TOKEN=leak1\\n'); print('API_KEY=leak2', flush=True)"
    rexproc.RexProcess([sys.executable, "-c", code], dict(os.environ), os.getcwd(), on_event)
    assert done.wait(30)
    text = repr(events)
    assert "leak1" not in text and "leak2" not in text and "TOKEN=***" in text


@pytest.mark.parametrize("endpoint, env, want", [
    ("http://127.0.0.1:4000", {"AI_REX_LITELLM__API_KEY": "k1", "AI_REX_API_KEY": "k2"}, "k1"),
    ("http://127.0.0.1:4000", {"AI_REX_API_KEY": "k2"}, "k2"),
    ("https://gw.example.com", {"AI_REX_API_KEY": "k2"}, "k2"),
    ("http://gw.example.com", {"AI_REX_API_KEY": "k2"}, None),      # never a key in clear text over the network
    ("http://127.0.0.1:4000", {}, None),
])
def test_models_key_rule(endpoint, env, want):
    """Review L2: /api/models sends the key the child would use, and never over non-loopback http."""
    assert rexproc.models_key(endpoint, env) == want


# ---------- round 6: a suspended child never stays behind, never runs unjobbed ----------

def _start_sleeper(monkeypatch, tmp_path, **patches):
    created = []
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        created.append(proc)
        return proc
    monkeypatch.setattr(rexproc.subprocess, "Popen", spy)
    for name, value in patches.items():
        monkeypatch.setattr(rexproc, name, value)
    env = dict(os.environ)
    argv = [sys.executable, "-c", "import time; time.sleep(60)"]
    with pytest.raises(RexError) as info:
        rexproc.RexProcess(argv, env, str(tmp_path), lambda event: None)
    return created[0], info.value


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_a_child_that_joins_no_job_is_killed_and_never_resumed(monkeypatch, tmp_path):
    resumed = []
    proc, error = _start_sleeper(monkeypatch, tmp_path, assign_job=lambda *a, **k: False,
                                 resume_process=lambda p: resumed.append(p) or True)
    assert "job object" in str(error) and resumed == []
    assert proc.wait(10) is not None
    assert proc.stdin.closed and proc.stdout.closed and proc.stderr.closed


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_a_failed_resume_closes_the_job_and_the_pipes(monkeypatch, tmp_path):
    closed = []
    real_close = rexproc._close_job
    monkeypatch.setattr(rexproc, "_close_job", lambda job, terminate=False: (closed.append(terminate),
                                                                          real_close(job, terminate))[1])
    proc, error = _start_sleeper(monkeypatch, tmp_path, resume_process=lambda p: False)
    assert "did not resume" in str(error)
    assert proc.wait(10) is not None
    assert proc.stdin.closed and proc.stdout.closed and proc.stderr.closed
    assert closed == [] or closed[-1] is True   # an own job is closed with terminate (none: nested jobs forbidden)


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_any_exception_before_resume_kills_the_child_and_is_raised(monkeypatch, tmp_path):
    def boom(proc, job=None):
        raise ZeroDivisionError("boom")
    created = []
    real_popen = subprocess.Popen
    monkeypatch.setattr(rexproc.subprocess, "Popen", lambda *a, **k: created.append(real_popen(*a, **k)) or created[-1])
    monkeypatch.setattr(rexproc, "assign_job", boom)
    with pytest.raises(ZeroDivisionError):
        rexproc.RexProcess([sys.executable, "-c", "import time; time.sleep(60)"], dict(os.environ), str(tmp_path),
                           lambda event: None)
    assert created[0].wait(10) is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_a_keyboard_interrupt_before_resume_kills_the_child_and_is_raised(monkeypatch, tmp_path):
    def interrupt(proc, job=None):
        raise KeyboardInterrupt
    created = []
    real_popen = subprocess.Popen
    monkeypatch.setattr(rexproc.subprocess, "Popen", lambda *a, **k: created.append(real_popen(*a, **k)) or created[-1])
    monkeypatch.setattr(rexproc, "assign_job", interrupt)
    with pytest.raises(KeyboardInterrupt):
        rexproc.RexProcess([sys.executable, "-c", "import time; time.sleep(60)"], dict(os.environ), str(tmp_path),
                           lambda event: None)
    assert created[0].wait(10) is not None
    assert created[0].stdin.closed and created[0].stdout.closed and created[0].stderr.closed
