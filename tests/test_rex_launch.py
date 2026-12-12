# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex`` modes: help, doctor, the availability rules (no display -> no ui, no TTY -> no cli), ui not built,
``rex web`` (the browser UI)."""
import pytest

from ai_runtime_rex.cli import launch
from ai_runtime_rex.cli.launch import Machine


def _m(terminal=True, display=True, toolkit=True):
    return Machine(terminal, display, "test display", toolkit, "test toolkit")


def _modes(m):
    return {name: (ok, why) for name, ok, why in launch.modes(m)}


@pytest.fixture
def tui_on(monkeypatch):
    """The TUI is hidden in 0.4.0 (launch.TUI_AVAILABLE is False); its availability rules stay tested for later."""
    monkeypatch.setattr(launch, "TUI_AVAILABLE", True)


def test_no_tty_means_no_cli_but_rt_works(tui_on):
    got = _modes(_m(terminal=False))
    assert got["rt"][0] is True
    assert got["cli"][0] is False and "no terminal" in got["cli"][1]


def test_missing_toolkit_names_py_vision_free(tui_on):
    got = _modes(_m(toolkit=False))
    assert got["cli"][0] is False and "py-vision-free" in got["cli"][1]
    assert _modes(_m())["cli"][0] is True


def test_ui_is_not_built_and_web_works_everywhere():
    got = _modes(_m(display=False, terminal=False))
    assert got["ui"] == (False, "not built yet; and no display here: use rex rt")
    assert got["web"][0] is True and "browser" in got["web"][1]   # a browser on this or the same machine
    assert _modes(_m())["ui"] == (False, "not built yet")


@pytest.mark.parametrize("env,platform,present", [
    ({}, "win32", True), ({}, "darwin", True), ({}, "linux", False),
    ({"DISPLAY": ":0"}, "linux", True), ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", True)])
def test_display_rules(env, platform, present):
    assert launch.display_present(env, platform)[0] is present


def test_help_lists_every_mode(capsys):
    assert launch.main(["help"]) == 0
    out = capsys.readouterr().out
    for word in ("rex rt", "rex ui", "rex web", "rex doctor", "modes here:"):
        assert word in out
    assert "rex cli" not in out and "cli" not in launch.USAGE  # the TUI is not shipped in 0.4.0
    assert launch.main([]) == 0 and capsys.readouterr().out == out


def test_ui_says_one_line_and_exits_2(capsys):
    assert launch.main(["ui"]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "rex ui: not built yet" in err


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


def test_rex_cli_says_it_is_not_available_and_never_loads_the_tui(capsys):
    import sys
    assert launch.main(["cli"]) == 2
    captured = capsys.readouterr()
    assert captured.err.strip() == "rex cli: not available in this release, use `rex rt`" and captured.out == ""
    assert "ai_runtime_rex.cli.app" not in sys.modules
    assert launch.TUI_AVAILABLE is False


def test_doctor_does_not_list_cli():
    assert "cli" not in _modes(_m())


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
    assert "rex cli" not in text and "rex rt   works" in text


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
