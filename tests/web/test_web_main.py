# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex web`` command line (design S4): flags, the start link, stop = every child stopped. No browser is opened."""
import io
import sys
import threading
import time
from pathlib import Path

import pytest

from ai_runtime_rex.web import __main__ as web_main

FAKE_REX = Path(__file__).resolve().parent / "fake_rex"


def test_flags_reach_the_config(tmp_path):
    args = web_main.parse_args(["--port", "0", "--workspace", str(tmp_path), "--model", "m1",
                                "--base-url", "http://127.0.0.1:9", "--local-tools"])
    cfg = web_main.build_config(args, environ={})
    assert (cfg.port, cfg.workspace, cfg.model, cfg.endpoint, cfg.local_tools) == \
        (0, str(tmp_path.resolve()), "m1", "http://127.0.0.1:9", True)


def test_workspace_defaults_to_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = web_main.build_config(web_main.parse_args([]), environ={})
    assert cfg.workspace == str(tmp_path.resolve()) and cfg.local_tools is False and cfg.port == 4100


@pytest.mark.parametrize("argv", [["--workspace", "relative/dir"], ["--port", "x"], ["--base-url", "ftp://x"]])
def test_bad_values_exit_2(argv, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert web_main.main(argv, environ={}) == 2
    assert capsys.readouterr().err.startswith("rex web: ")


def test_serve_prints_the_link_and_stop_ends_every_child(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(web_main.webbrowser, "open", lambda url: opened.append(url))
    out = io.StringIO()
    holder = {}
    args = web_main.parse_args(["--port", "0", "--workspace", str(tmp_path), "--model", "m1"])
    cfg = web_main.build_config(args, environ={})
    t = threading.Thread(target=web_main.serve, args=(cfg, False, out),
                         kwargs={"ready": holder.update, "rex_root": str(FAKE_REX)}, daemon=True)
    t.start()
    end = time.monotonic() + 10
    while "server" not in holder and time.monotonic() < end:
        time.sleep(0.05)
    srv = holder["server"]
    assert "Open: http://127.0.0.1:%d/#c=" % srv.port in out.getvalue()      # a one-time code in the fragment
    ses = srv.new_session()
    ses.start(srv.cfg, "", "m1", str(tmp_path), {"rex_root": srv.rex_root})
    rex = ses.rex
    srv.shutdown()                       # what Ctrl+C / a closed console does
    t.join(20)
    assert not t.is_alive()
    end = time.monotonic() + 15
    while rex.running and time.monotonic() < end:
        time.sleep(0.05)
    assert not rex.running and not srv.sessions
    assert opened == []                  # --open was not given: no browser


def test_open_flag_opens_the_link(monkeypatch):
    opened = []
    monkeypatch.setattr(web_main.webbrowser, "open", lambda url: opened.append(url))
    web_main.open_browser("http://127.0.0.1:1/#c=x", True)
    web_main.open_browser("http://127.0.0.1:1/#c=y", False)
    assert opened == ["http://127.0.0.1:1/#c=x"]


def test_a_signal_stops_serve_and_every_child_and_grandchild(tmp_path):
    """Review M-e: rex web in its own process; Ctrl+Break (Windows) or SIGTERM (POSIX) ends the server, the rex
    child and the child's grandchild. No window: the driver shares this console, the children have none."""
    import json
    import os
    import signal
    import subprocess
    from test_web_process import Watch, alive
    root = str(Path(__file__).resolve().parents[2])
    driver = str(Path(__file__).resolve().parent / "serve_driver.py")
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen([sys.executable, "-I", driver, root, str(tmp_path)], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, **kw)
    try:
        pids = json.loads(p.stdout.readline())
        watches = {name: Watch(pid) for name, pid in pids.items()}   # handles: a reused pid cannot fool the check
        assert alive(pids["child"]) and alive(pids["grandchild"])
        os.kill(p.pid, signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
        assert p.wait(30) == 0
    finally:
        if p.poll() is None:
            p.kill()
    survivors = [name for name, watch in watches.items() if not watch.gone(15)]
    assert survivors == []
