# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, opencode/iceman-free
# Licensed under MIT License
"""TUI plan step T1: the ``rex`` skeleton. Headless open and quit at 100 x 30, 80 x 25 and under the Linux console
profile; the menu bar has the MVP shape with later items selectable ("not implemented yet"); ``rex`` without a terminal prints one line and
exits 2; ``import ai_runtime_rex.cli`` imports no engine module and no toolkit; the vendored toolkit goes first on
``sys.path`` (D6). The toolkit (``py_vision_free``) is vendored in step T0; until then the headless tests use an
installed copy and skip without one."""
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MENU_TITLES = ["▟▛", "Rex", "Edit", "Chat", "Model", "Kiko", "Tools", "Options", "Window", "Help"]


def _env():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "PYTHONPATH"))}
    env["PYTHONPATH"] = str(ROOT)
    return env


def _open_and_quit(width, height, environ=None):
    """Build RexApp on a headless terminal, press Alt-X, run; returns (app, terminal). Fails instead of hanging."""
    pytest.importorskip("py_vision_free")
    from py_vision_free.color import detect_depth
    from py_vision_free.events import key_event, key_spec
    from py_vision_free.platform.headless import HeadlessTerminal

    from ai_runtime_rex.cli.app import RexApp
    terminal = HeadlessTerminal(width, height)
    if environ is not None:
        terminal.depth = detect_depth(environ)
    app = RexApp(terminal)
    name, mods = key_spec("Alt+X")
    terminal.feed_events(key_event(name, mods))
    runner = threading.Thread(target=app.run, daemon=True)
    runner.start()
    runner.join(10)
    assert not runner.is_alive(), "Alt-X did not quit"
    return app, terminal


@pytest.mark.parametrize("width, height, environ", [
    (100, 30, None), (80, 25, None), (80, 25, {"TERM": "linux"}),
], ids=["100x30", "80x25", "linux"])
def test_opens_and_quits_with_alt_x(width, height, environ):
    app, terminal = _open_and_quit(width, height, environ)
    assert terminal.started and terminal.stopped
    rows = app.screen.back.snapshot()
    assert len(rows) == height and all(len(r) == width for r in rows)
    assert rows[0].split() == MENU_TITLES
    assert "Alt-X Exit" in rows[-1] and "F10 Menu" in rows[-1]


def test_later_items_stay_enabled_and_say_not_implemented_yet(monkeypatch):
    pytest.importorskip("py_vision_free")
    from py_vision_free import Command
    from py_vision_free.events import command_event

    from ai_runtime_rex.cli import app as rex_app
    app, _ = _open_and_quit(80, 25)
    assert all(app.command_enabled(c) for c in rex_app.LATER)  # nothing is greyed out without a reason
    assert app.command_enabled(Command.QUIT)
    used = {cmd for _, items in rex_app.MENUS for _, cmd, _ in items if cmd}
    assert set(rex_app.LATER) <= used and rex_app.CM_SETTINGS not in rex_app.LATER  # every later command already has its place in the menu
    shown = []
    monkeypatch.setattr(rex_app, "message_box", lambda program, text, title: shown.append((title, text)))
    app.handle_own_command(command_event(rex_app.CM_FIND))
    app.handle_own_command(command_event(rex_app.CM_MODEL))
    assert [t for _, t in shown] == ["Find: not implemented yet", "Switch model: not implemented yet"]


def test_rex_without_a_terminal_prints_one_line_and_exits_2():
    r = subprocess.run([sys.executable, "-P", "-m", "ai_runtime_rex.cli.main"], stdin=subprocess.DEVNULL,
                       capture_output=True, env=_env(), cwd=ROOT, timeout=60)
    assert r.returncode == 2
    assert r.stderr.decode().strip() == "rex needs a terminal; use ai-rex for pipes and scripts"
    assert r.stdout == b""


def test_missing_toolkit_is_one_line_and_exit_3(monkeypatch, capsys, tmp_path):
    from ai_runtime_rex.cli import main, paths
    monkeypatch.setattr(main, "has_terminal", lambda *a: True)
    monkeypatch.setattr(paths, "TOOLKIT", "no_such_toolkit_pkg")
    monkeypatch.setattr(paths, "install_dir", lambda: tmp_path)
    assert main.main([]) == 3
    err = capsys.readouterr().err
    assert err.startswith("rex: the text UI toolkit (no_such_toolkit_pkg) is missing") and err.count("\n") == 1


def test_import_cli_loads_no_engine_and_no_toolkit():
    code = ("import sys, ai_runtime_rex.cli, ai_runtime_rex.cli.main, ai_runtime_rex.cli.paths; "
            "bad = sorted(m for m in sys.modules if m.startswith(('ai_runtime_rex.core', 'ai_runtime_rex.api', "
            "'ai_runtime_rex.runtime', 'ai_runtime_rex.extras', 'runtime', 'rexlib', 'kikolib', "
            "'py_vision_free', 'py_" + "tvision'))); print(bad)")
    r = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, env=_env(), cwd=ROOT, timeout=60)
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout.decode().strip() == "[]"


def test_vendored_toolkit_goes_first_on_sys_path(monkeypatch, tmp_path):
    from ai_runtime_rex.cli import main, paths
    (tmp_path / "vendor" / paths.TOOLKIT).mkdir(parents=True)
    monkeypatch.setattr(paths, "install_dir", lambda: tmp_path)
    vendor = str(tmp_path / "vendor")
    monkeypatch.setattr(sys, "path", ["elsewhere", vendor, *sys.path])
    main.use_vendored_toolkit()
    assert sys.path[0] == vendor and sys.path.count(vendor) == 1


def test_has_terminal_needs_both_streams():
    from ai_runtime_rex.cli.main import has_terminal

    class Tty:
        def __init__(self, tty):
            self.tty = tty

        def isatty(self):
            return self.tty
    assert has_terminal(Tty(True), Tty(True))
    assert not has_terminal(Tty(True), Tty(False)) and not has_terminal(Tty(False), Tty(True))


def test_launchers_exist_next_to_ai_rex():
    assert (ROOT / "rex").is_file() and (ROOT / "rex.cmd").is_file()
    assert "ai_runtime_rex.cli.launch" in (ROOT / "rex").read_text(encoding="utf-8")
    assert "ai_runtime_rex.cli.launch" in (ROOT / "rex.cmd").read_text(encoding="utf-8")
