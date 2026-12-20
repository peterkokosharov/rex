# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex`` modes: help, doctor, the availability rules (no display -> no ui, no TTY -> no cli), ui not built,
``rex web`` (the browser UI)."""
import subprocess
import sys

import pytest

from ai_runtime_rex.cli import launch
from ai_runtime_rex.cli.launch import Machine


def _m(terminal=True, display=True, toolkit=True):
    return Machine(terminal, display, "test display", toolkit, "test toolkit")


def _modes(m):
    return {name: (ok, why) for name, ok, why in launch.modes(m)}


def test_no_tty_means_no_cli_but_rt_works():
    got = _modes(_m(terminal=False))
    assert got["rt"][0] is True
    assert got["cli"][0] is False and "no terminal" in got["cli"][1]


def test_missing_toolkit_names_py_vision_free():
    got = _modes(_m(toolkit=False))
    assert got["cli"][0] is False and "py-vision-free" in got["cli"][1]
    assert _modes(_m())["cli"][0] is True


def test_ui_is_not_built_web_works_everywhere_and_no_display_points_to_rt():
    got = _modes(_m(display=False, terminal=False))
    assert got["ui"] == (False, "not implemented yet; and no display here: use rex rt")
    assert got["web"][0] is True and "browser" in got["web"][1]   # a browser on this or the same machine
    assert _modes(_m())["ui"] == (False, "not implemented yet")
    assert _modes(_m())["wizard"] == (False, "not implemented yet") and _modes(_m())["doctor"][0] is True
    assert list(_modes(_m())) == ["rt", "cli", "autodiscovery", "wizard", "ui", "web", "llmproxy", "mcp-server", "doctor", "sysinfo", "help"]


@pytest.mark.parametrize("env,platform,present", [
    ({}, "win32", True), ({}, "darwin", True), ({}, "linux", False),
    ({"DISPLAY": ":0"}, "linux", True), ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", True)])
def test_display_rules(env, platform, present):
    assert launch.display_present(env, platform)[0] is present


def test_help_lists_every_mode(capsys):
    assert launch.main(["help"]) == 0
    out = capsys.readouterr().out
    for word in ("rex rt", "rex cli", "rex wizard", "rex ui", "rex web", "rex doctor", "modes here:"):
        assert word in out
    assert "cli" in launch.USAGE  # the TUI is back (reopened 2026-12-13)
    assert launch.main([]) == 0 and capsys.readouterr().out == out


@pytest.mark.parametrize("mode", ["ui", "wizard"])
def test_planned_modes_say_one_line_and_exit_2(capsys, mode):
    assert launch.main([mode]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and f"rex {mode}: not implemented yet (planned: " in err


def test_rex_web_help_exits_0_and_names_the_flags(capsys):
    with pytest.raises(SystemExit) as exc:
        launch.main(["web", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--port", "--workspace", "--model", "--base-url", "--local-tools", "--open", "--config"):
        assert flag in out


def test_rex_web_unknown_flag_exits_2(capsys):
    with pytest.raises(SystemExit) as exc:
        launch.main(["web", "--bogus"])
    assert exc.value.code == 2
    assert "usage: rex web" in capsys.readouterr().err


def test_rex_cli_starts_the_tui_and_passes_its_exit_code(monkeypatch):
    from ai_runtime_rex.cli import main as tui
    monkeypatch.setattr(tui, "main", lambda *a, **k: 7)
    assert launch.TUI_AVAILABLE is True
    assert launch.main(["cli"]) == 7


def test_rex_cli_without_terminal_or_toolkit_gives_a_clear_error(monkeypatch, capsys):
    from ai_runtime_rex.cli import main as tui
    assert launch.main(["cli"]) == 2  # pytest has no terminal on stdin/stdout
    assert "needs a terminal" in capsys.readouterr().err
    monkeypatch.setattr(tui, "has_terminal", lambda *a, **k: True)
    monkeypatch.setattr(tui, "use_vendored_toolkit", lambda: False)
    assert launch.main(["cli"]) == 3
    assert "py_vision_free" in capsys.readouterr().err


def test_doctor_lists_cli():
    assert "cli" in _modes(_m())


def test_unknown_word_is_usage_exit_2(capsys):
    assert launch.main(["frobnicate"]) == 2
    assert capsys.readouterr().err.strip() == launch.USAGE


def test_doctor_lines_report_config_and_backend():
    rows = {"config": "file        C:\\x\\rex.config  (install folder)", "base_url": "http://127.0.0.1:9/v1  [default]"}
    seen = []

    def prober(url):
        seen.append(url)
        return False, "refused"
    text = "\n".join(launch.doctor_lines(_m(terminal=False, display=False), rows, "", prober))
    assert seen == ["http://127.0.0.1:9/v1"]
    assert "config          yes  C:\\x\\rex.config (install folder)" in text
    assert "backend         no   refused; start your backend (kiko" in text
    assert "rex cli    no: no terminal" in text and "rex rt     works" in text


def test_doctor_without_config_says_no():
    rows = {"config": "file        none  (no install folder (running from a checkout))"}
    text = "\n".join(launch.doctor_lines(_m(), rows, "", lambda u: (True, "x")))
    assert "config          no   none (no install folder" in text
    assert "backend         no   no base_url known" in text


def test_doctor_never_prints_userinfo_of_base_url(monkeypatch):
    import urllib.request

    class Opener:
        def open(self, url, timeout):
            raise OSError("refused")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())
    rows = {"config": "file  C:\\x\\rex.config", "base_url": "http://bob:s3cret@10.0.0.5:8080/v1?k=1  [file]"}
    text = "\n".join(launch.doctor_lines(_m(), rows, ""))
    assert "s3cret" not in text and "bob" not in text
    assert "http://10.0.0.5:8080/health" in text
    assert launch.display_url("https://u:p@[::1]:9/v1") == "https://[::1]:9/v1"
    assert "p@" not in launch.probe("ftp://u:p@host/x")[1]


def test_probe_rejects_non_http():
    assert launch.probe("ftp://x")[0] is False


def test_wizard_message_is_exact(capsys):
    assert launch.main(["wizard"]) == 2
    assert capsys.readouterr().err.strip() == (
        "rex wizard: not implemented yet (planned: allow/deny rex tools and install plug-ins "
        "via the plug-in host)")


def test_doctor_and_help_list_the_same_modes_rows():
    rows = launch.mode_lines(_m(terminal=False))
    assert [r.split()[1] for r in rows] == ["rt", "cli", "autodiscovery", "wizard", "ui", "web", "llmproxy", "mcp-server", "doctor", "sysinfo", "help"]
    text = "\n".join(launch.doctor_lines(_m(terminal=False), {}, "", lambda u: (True, "x")))
    assert all(r in text for r in rows)
    assert "rex wizard no: not implemented yet" in text and "rex doctor works" in text


def test_repl_doctor_lists_the_modes(monkeypatch, capsys):
    from ai_runtime_rex.core import Config
    from runtime import repl_commands
    monkeypatch.setattr("ai_runtime_rex.core.llm.LiteLLMClient.from_config",
                        classmethod(lambda cls, config: (_ for _ in ()).throw(RuntimeError("no backend"))))
    assert repl_commands._cmd_doctor(Config({}), {}) == 0
    out = capsys.readouterr().out
    assert "modes:" in out and "rex wizard" in out and "rex doctor works" in out


def test_show_config_has_a_short_timeout_and_no_orphan(monkeypatch):
    from ai_runtime_rex.appkit import backend
    real_popen = subprocess.Popen  # a child that surely outlives the timeout: a fast runner could finish the real one in 10 ms

    def slow_popen(_cmd, **kwargs):
        return real_popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)

    monkeypatch.setattr(backend.subprocess, "Popen", slow_popen)
    rows, error = backend.show_config(timeout=0.5)
    assert rows == {} and error.startswith("timed out")
    assert launch.show_config is backend.show_config and backend.show_config.__defaults__ == (10.0,)
