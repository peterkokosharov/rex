# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.container``: every detection rule, the precedence code > config > ``REX_CONTAINER`` > detection,
strict parsing of the config file and the variable, never raising on broken inputs, and the evidence sources."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import FrozenInstanceError

import pytest

from rexlib.container import (CHANNELS, HOST_APPS, MODES, Container, ContainerError, Evidence, OsInfo, Probe,
                              detect_container, load_config, parse_env)
from rexlib.container import detect, probe as probe_module


def make(env=None, files=None, parents=(), platform="linux", tty=False, uname=("Linux", "6.8", "x86_64")):
    """A probe over a fake world: ``files`` maps path -> text (present files), ``tty`` both streams."""

    class Stream:
        def isatty(self):
            return tty

    files = files or {}
    return Probe(env=env or {}, platform=platform, read_file=files.get, parents=lambda: tuple(parents),
                 uname=lambda: uname, streams=(Stream(), Stream()))


def field(found: Container, name: str) -> Evidence:
    return next(e for e in found.evidence if e.field == name)


# --- host_app ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("env, app, source", [
    ({"TMUX": "/tmp/tmux-1/default,1,0"}, "tmux", "detected: TMUX is set"),
    ({"STY": "123.pts-0.host"}, "screen", "detected: STY is set"),
    ({"TERMINAL_EMULATOR": "JetBrains-JediTerm"}, "intellij", "detected: TERMINAL_EMULATOR=JetBrains-JediTerm"),
    ({"TERM_PROGRAM": "vscode"}, "vscode", "detected: TERM_PROGRAM=vscode"),
    ({"TERM_PROGRAM": "Apple_Terminal"}, "apple-terminal", "detected: TERM_PROGRAM=Apple_Terminal"),
    ({"TERM_PROGRAM": "iTerm.app"}, "iterm", "detected: TERM_PROGRAM=iTerm.app"),
    ({"WT_SESSION": "0f0e-guid"}, "windows-terminal", "detected: WT_SESSION is set"),
    ({"SSH_CONNECTION": "10.0.0.1 5000 10.0.0.2 22"}, "ssh", "detected: SSH_CONNECTION is set"),
    ({"SSH_TTY": "/dev/pts/3"}, "ssh", "detected: SSH_TTY is set"),
    ({}, "unknown", "detected: no host hint"),
])
def test_host_app_rules(env, app, source):
    found = detect_container(probe=make(env))
    assert (found.host_app, found.source_of("host_app")) == (app, source)


def test_multiplexer_wins_over_the_terminal_and_ide_over_ssh():
    assert detect_container(probe=make({"TMUX": "x", "TERM_PROGRAM": "vscode"})).host_app == "tmux"
    both = {"TERMINAL_EMULATOR": "JetBrains-JediTerm", "SSH_TTY": "/dev/pts/1"}
    assert detect_container(probe=make(both)).host_app == "intellij"


@pytest.mark.parametrize("parents, app", [
    (("bash", "idea64.exe"), "intellij"), (("python.exe", "Code.exe"), "vscode"),
    (("cmd.exe", "WindowsTerminal.exe"), "windows-terminal"), (("sshd",), "ssh"), (("tmux: server",), "tmux"),
    (("screen",), "screen"), (("OpenConsole.exe",), "unknown"), (("conhost.exe",), "unknown"),
    (("bash", "zsh", "init"), "unknown"),
])
def test_parent_process_rules_nearest_first(parents, app):
    found = detect_container(probe=make(parents=parents))
    assert found.host_app == app
    if app != "unknown":
        assert found.source_of("host_app").startswith("detected: parent process ")


def test_parent_lookup_is_skipped_when_an_env_hint_or_declaration_answers():
    def boom():
        raise AssertionError("parents read although not needed")
    world = make({"WT_SESSION": "x"})
    assert detect_container(probe=Probe(env=world.env, parents=boom)).host_app == "windows-terminal"
    assert detect_container(host_app="vscode", probe=Probe(parents=boom)).host_app == "vscode"


def test_windows_console_without_hints_is_conhost_only_when_interactive():
    assert detect_container(probe=make(platform="win32", tty=True)).host_app == "conhost"
    assert detect_container(probe=make(platform="win32", tty=False)).host_app == "unknown"
    assert detect_container(probe=make({"TERM_PROGRAM": "mintty"}, platform="win32", tty=True)).host_app == "unknown"
    assert detect_container(probe=make(platform="linux", tty=True)).host_app == "unknown"


def test_values_with_addresses_or_paths_never_reach_a_source():
    env = {"SSH_CONNECTION": "10.1.2.3 5000 10.9.9.9 22", "TMUX": "/tmp/secret-socket,1,0", "WT_SESSION": "guid-1"}
    text = json.dumps(detect_container(probe=make(env)).to_dict())
    assert "10.1.2.3" not in text and "secret-socket" not in text and "guid-1" not in text


# --- mode and hints -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("env, files, mode, hint", [
    ({}, {"/.flatpak-info": "[Application]"}, "sandbox", "flatpak"),
    ({}, {"/run/.containerenv": ""}, "docker", "podman"),
    ({"container": "podman"}, {}, "docker", "podman"),
    ({}, {"/.dockerenv": ""}, "docker", None),
    ({}, {"/proc/1/cgroup": "12:pids:/docker/abc"}, "docker", None),
    ({}, {"/proc/1/cgroup": "0::/system.slice/containerd.service"}, "docker", None),
    ({}, {"/proc/1/cgroup": "1:name=systemd:/kubepods/burstable/pod1"}, "docker", None),
    ({"container": "docker"}, {}, "docker", None),
    ({}, {"/proc/1/cgroup": "0::/init.scope"}, "native", None),
    ({}, {}, "native", None),
])
def test_mode_rules(env, files, mode, hint):
    found = detect_container(probe=make(env, files))
    assert found.mode == mode and found.source_of("mode").startswith("detected: ")
    assert found.hints == ((hint,) if hint else ())


def test_windows_sandbox_user_and_posix_files_ignored_on_windows():
    sandbox = detect_container(probe=make({"USERNAME": "WDAGUtilityAccount"}, platform="win32"))
    assert sandbox.mode == "sandbox" and "WDAGUtilityAccount" in sandbox.source_of("mode")
    assert detect_container(probe=make({"USERNAME": "WDAGUtilityAccount"})).mode == "native"  # Windows only
    assert detect_container(probe=make(files={"/.dockerenv": ""}, platform="win32")).mode == "native"


@pytest.mark.parametrize("env, hints", [
    ({"WSL_DISTRO_NAME": "Ubuntu-24.04"}, ("wsl",)), ({"CI": "true"}, ("ci",)), ({"CI": "1"}, ("ci",)),
    ({"CI": "false"}, ()), ({"CI": "0"}, ()), ({"GITHUB_ACTIONS": "true"}, ("ci",)),
    ({"CODESPACES": "true"}, ("codespaces",)), ({"CODESPACES": "false"}, ()),
    ({"CI": "true", "CODESPACES": "true", "WSL_DISTRO_NAME": "x"}, ("ci", "codespaces", "wsl")),
])
def test_hint_rules(env, hints):
    found = detect_container(probe=make(env))
    assert found.hints == hints and found.mode == "native"
    assert [e.value for e in found.evidence if e.field == "hint"] == sorted(hints, key=["wsl", "ci",
                                                                                       "codespaces"].index)


def test_embedded_is_never_detected_only_declared():
    world = make({"TERM_PROGRAM": "vscode", "CI": "1", "container": "podman"}, {"/.dockerenv": ""})
    found = detect_container(probe=world)
    assert found.mode != "embedded" and found.channel != "embedded"
    declared = detect_container(mode="embedded", channel="embedded", probe=world)
    assert (declared.mode, declared.channel) == ("embedded", "embedded")
    assert declared.source_of("mode") == declared.source_of("channel") == "declared in code"
    assert declared.hints == ("ci", "podman")  # hints are still detected


# --- interactive, os -----------------------------------------------------------------------------------------------

def test_interactive_needs_both_streams():
    class Tty:
        def __init__(self, answer):
            self.answer = answer

        def isatty(self):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
    assert detect_container(probe=Probe(streams=(Tty(True), Tty(True)))).interactive is True
    for streams, why in [((Tty(True), Tty(False)), "stdout"), ((None, Tty(True)), "stdin"),
                         ((Tty(ValueError("closed")), Tty(True)), "stdin"), ((), "no standard streams"),
                         ((object(), Tty(True)), "stdin")]:
        found = detect_container(probe=Probe(streams=streams))
        assert found.interactive is False and why in found.source_of("interactive")


def test_os_release_and_fallbacks():
    pretty = make(files={"/etc/os-release": 'NAME="Ubuntu"\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n'})
    found = detect_container(probe=pretty)
    assert found.os == OsInfo("Linux", "6.8", "Ubuntu 24.04.1 LTS", "x86_64")
    assert found.source_of("os.distro") == "detected: /etc/os-release"
    lib = detect_container(probe=make(files={"/usr/lib/os-release": "NAME=Alpine\nVERSION_ID=3.20\n# c\nbad line"}))
    assert lib.os.distro == "Alpine 3.20" and lib.source_of("os.distro") == "detected: /usr/lib/os-release"
    assert detect_container(probe=make(files={"/etc/os-release": "PRETTY_NAME=\"A\x1b[31mB\"\n"})).os.distro == "A[31mB"
    windows = detect_container(probe=make(files={"/etc/os-release": "NAME=X"}, platform="win32",
                                          uname=("Windows", "11 (build 26200)", "AMD64")))
    assert windows.os == OsInfo("Windows", "11 (build 26200)", "unknown", "AMD64")
    assert detect_container(probe=make(uname=("", "", ""))).os == OsInfo()


def test_real_uname_and_real_parents_never_raise():
    system, release, machine = probe_module.real_uname(sys.platform, {"PROCESSOR_ARCHITECTURE": "AMD64"})
    assert system != "unknown" and release and machine
    assert all(isinstance(name, str) for name in probe_module.real_parents(sys.platform))
    assert probe_module.real_parents("plan9") == ()


def test_walk_parents_and_linux_proc():
    table = {10: (5, "python"), 5: (1, "bash"), 1: (0, "init"), 7: (8, "a"), 8: (7, "b")}
    assert probe_module.walk_parents(table, 10) == ("bash", "init")
    assert probe_module.walk_parents(table, 7) == ("b",)  # stops at the loop
    assert probe_module.walk_parents(table, 99) == ()
    proc = {"/proc/10/stat": "10 (py) thon) S 5 1", "/proc/5/comm": "bash\n", "/proc/5/stat": "5 (bash) S 1 1",
            "/proc/1/comm": "systemd\n", "/proc/1/stat": "1 (systemd) S 0 1"}
    assert probe_module.linux_parents(proc.get, 10) == ("bash", "systemd")
    assert probe_module.linux_parents({"/proc/3/stat": "garbage"}.get, 3) == ()


# --- precedence --------------------------------------------------------------------------------------------------

def test_precedence_code_over_config_over_env_over_detection(tmp_path):
    config = tmp_path / "container.toml"
    config.write_text('channel = "gui"\nhost_app = "vscode"\n', encoding="utf-8")
    env = {"REX_CONTAINER": "channel=web;host_app=ssh;mode=sandbox;interactive=true", "TMUX": "x"}
    found = detect_container(channel="tui", config=config, probe=make(env, {"/.dockerenv": ""}))
    assert (found.channel, found.source_of("channel")) == ("tui", "declared in code")
    assert (found.host_app, found.source_of("host_app")) == ("vscode", "config file")
    assert (found.mode, found.source_of("mode")) == ("sandbox", "env REX_CONTAINER")
    assert (found.interactive, found.source_of("interactive")) == (True, "env REX_CONTAINER")
    plain = detect_container(probe=make({"TMUX": "x"}, {"/.dockerenv": ""}))
    assert (plain.host_app, plain.mode, plain.channel) == ("tmux", "docker", "cli")
    assert plain.source_of("channel") == "detected: default (no channel declared)"


def test_missing_config_file_is_skipped(tmp_path):
    found = detect_container(config=tmp_path / "none.toml", probe=make({"REX_CONTAINER": "channel=gui"}))
    assert found.channel == "gui" and not [e for e in found.evidence if e.field == "refused"]


def test_bad_code_arguments_raise():
    with pytest.raises(ContainerError, match="channel: value not allowed"):
        detect_container(channel="desktop", probe=make())
    with pytest.raises(ContainerError, match="interactive must be true or false"):
        detect_container(interactive="yes", probe=make())  # type: ignore[arg-type]


# --- strict parsing ---------------------------------------------------------------------------------------------

def test_parse_env_accepts_the_documented_form():
    assert parse_env(" channel = gui ; host_app=vscode;interactive=false;mode=embedded") == {
        "channel": "gui", "host_app": "vscode", "interactive": False, "mode": "embedded"}


@pytest.mark.parametrize("text, message", [
    ("colour=red", r"unknown key at REX_CONTAINER entry 1 \(not shown\)"),
    ("channel=desktop", "channel: value not allowed"),
    ("channel=gui;channel=tui", "names 'channel' twice"), ("channel", "is not key=value"),
    ("channel=gui;", "is not key=value"), (";channel=gui", "is not key=value"), ("=gui", "is not key=value"),
    ("interactive=yes", "interactive must be true or false"), ("interactive=True", "interactive must be true"),
    ("channel=" + "x" * 1100, "longer than 1024"), ("host_app=Code", "host_app: value not allowed"),
])
def test_parse_env_is_strict(text, message):
    with pytest.raises(ContainerError, match=message):
        parse_env(text)


def test_load_config_reads_the_documented_keys(tmp_path):
    path = tmp_path / "container.toml"
    path.write_text('channel = "gui"\nmode = "embedded"\nhost_app = "unknown"\ninteractive = false\n', "utf-8")
    assert load_config(path) == {"channel": "gui", "mode": "embedded", "host_app": "unknown", "interactive": False}


@pytest.mark.parametrize("content, message", [
    ('colour = "red"\n', r"unknown key at config key 1 \(not shown\)"),
    ('channel = 1\n', "channel: value not allowed"),
    ('interactive = "false"\n', "interactive must be true or false"), ('[container]\nchannel = "gui"\n',
                                                                       "unknown key at config key 1"),
    ('channel = "gui\n', "not valid TOML"), (b"\xff\xfe", "not valid TOML"), ("x" * 70000, "larger than"),
], ids=lambda value: f"{value[:20]}..." if isinstance(value, str) and len(value) > 60 else None)
# (short ids: Windows caps PYTEST_CURRENT_TEST at 32767 characters, a 70000-character id broke the setup)
def test_load_config_is_strict(tmp_path, content, message):
    path = tmp_path / "container.toml"
    (path.write_bytes if isinstance(content, bytes) else path.write_text)(content)
    with pytest.raises(ContainerError, match=message):
        load_config(path)


def test_load_config_missing_file_raises_when_called_directly(tmp_path):
    with pytest.raises(ContainerError, match="cannot read"):
        load_config(tmp_path / "missing.toml")
    with pytest.raises(ContainerError, match="not a regular file"):
        load_config(tmp_path)  # a directory


def _deep(tmp_path, levels=1000):
    path = tmp_path / "container.toml"
    path.write_text("channel = " + "[" * levels + "]" * levels + "\n", encoding="utf-8")
    return path


def test_deeply_nested_config_is_refused_not_a_crash(tmp_path):
    path = _deep(tmp_path)
    with pytest.raises(ContainerError, match="cannot be read|not valid TOML|not allowed"):
        load_config(path)
    found = detect_container(config=path, probe=make())
    assert found.channel == "cli"
    assert [e.source for e in found.evidence if e.field == "refused"] == ["config file"]


def test_layers_boundary_catches_any_error(monkeypatch, tmp_path):
    from rexlib.container import resolve
    path = tmp_path / "container.toml"
    path.write_text('channel = "gui"\n', encoding="utf-8")
    monkeypatch.setattr(resolve, "load_config", lambda p: (_ for _ in ()).throw(MemoryError()))
    monkeypatch.setattr(resolve, "parse_env", lambda t: (_ for _ in ()).throw(RecursionError()))
    found = detect_container(config=path, probe=make({"REX_CONTAINER": "channel=gui"}))
    assert found.channel == "cli"
    assert [e.value for e in found.evidence if e.field == "refused"] == ["failed (MemoryError)",
                                                                           "failed (RecursionError)"]


SECRET = "sk-ant-SECRET"


def test_refused_values_and_raw_env_values_never_reach_the_evidence(tmp_path):
    config = tmp_path / "container.toml"
    config.write_text(f'host_app = "{SECRET}"\n', encoding="utf-8")
    env = {"REX_CONTAINER": f"channel={SECRET}", "CI": SECRET, "WSL_DISTRO_NAME": SECRET}
    found = detect_container(config=config, probe=make(env))
    text = json.dumps(found.to_dict())
    assert SECRET not in text and "SECRET" not in text
    assert found.source_of("hint") and "CI is set" in text and "WSL_DISTRO_NAME is set" in text
    for bad in (f"{SECRET}", f"channel=gui;{SECRET}", f"interactive={SECRET}"):
        with pytest.raises(ContainerError) as info:
            parse_env(bad)
        assert "SECRET" not in str(info.value)


@pytest.mark.parametrize("text", [f"{SECRET}=gui", f"channel=gui;{SECRET}=1", f"{SECRET}=a;{SECRET}=b"])
def test_an_unknown_key_name_is_never_echoed(text, tmp_path):
    """Review nit (container step): an unknown key NAME may be a pasted key; only its position is shown."""
    with pytest.raises(ContainerError) as info:
        parse_env(text)
    assert "SECRET" not in str(info.value) and "sk-" not in str(info.value) and "entry" in str(info.value)
    config = tmp_path / "container.toml"
    config.write_text(f'channel = "gui"\n"{SECRET}" = "x"\n', encoding="utf-8")
    with pytest.raises(ContainerError) as info:
        load_config(config)
    assert "SECRET" not in str(info.value) and "config key 2" in str(info.value)
    found = detect_container(config=config, probe=make({"REX_CONTAINER": text}))
    assert "SECRET" not in json.dumps(found.to_dict())


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO")
def test_a_fifo_never_blocks(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    assert probe_module.read_text(str(fifo)) is None
    with pytest.raises(ContainerError, match="not a regular file"):
        load_config(fifo)


def test_read_regular_limits_and_refuses_non_files(tmp_path):
    big = tmp_path / "big"
    big.write_bytes(b"x" * 100)
    assert probe_module.read_regular(big, 10) == b"x" * 10
    assert probe_module.read_regular(tmp_path) is None and probe_module.read_text(str(tmp_path / "no")) is None


def test_a_broken_source_is_refused_whole_and_recorded(tmp_path):
    config = tmp_path / "container.toml"
    config.write_text('channel = "gui"\ncolour = "red"\n', encoding="utf-8")
    env = {"REX_CONTAINER": "host_app=vscode;oops", "TERM_PROGRAM": "iTerm.app"}
    found = detect_container(config=config, probe=make(env))
    assert found.channel == "cli" and found.host_app == "iterm"  # neither source used, not even its good keys
    refused = [e for e in found.evidence if e.field == "refused"]
    assert [e.source for e in refused] == ["config file", "env REX_CONTAINER"]
    assert "config key 2" in refused[0].value and "colour" not in refused[0].value
    assert "entry 2" in refused[1].value and "oops" not in refused[1].value


# --- never raises -------------------------------------------------------------------------------------------------

class BrokenEnv(dict):
    def get(self, *args, **kwargs):
        raise RuntimeError("env broke")

    def __getitem__(self, key):
        raise RuntimeError("env broke")


def _raise(*args):
    raise RuntimeError("broken")


def test_never_raises_with_broken_inputs():
    class BadStream:
        def isatty(self):
            raise RuntimeError("no")
    broken = Probe(env=BrokenEnv(), platform="linux", read_file=_raise, parents=_raise, uname=_raise,
                   streams=(BadStream(), BadStream()))
    found = detect_container(probe=broken)
    assert (found.host_app, found.mode, found.channel, found.interactive) == ("unknown", "native", "cli", False)
    assert found.os == OsInfo()
    assert "failed (RuntimeError)" in found.source_of("host_app")
    assert "failed (RuntimeError)" in found.source_of("mode")
    assert "failed (RuntimeError)" in found.source_of("interactive")
    assert "failed (RuntimeError)" in found.source_of("os.system")


@pytest.mark.parametrize("files", [{"/etc/os-release": "\x00\x00=\n" * 50}, {"/proc/1/cgroup": "\ud800"},
                                   {"/etc/os-release": "PRETTY_NAME=" + "y" * 5000}])
def test_strange_file_contents_never_raise(files):
    found = detect_container(probe=make(files=files))
    assert found.mode in MODES and len(found.os.distro) <= 80


def test_real_detection_uses_no_subprocess_and_no_network(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", _raise)
    monkeypatch.setattr(socket, "socket", _raise)
    found = detect_container()
    assert found.host_app in HOST_APPS and found.mode in MODES and found.channel in CHANNELS


def test_detection_is_fast():
    world = make({"TERM_PROGRAM": "vscode"}, {"/etc/os-release": "NAME=X", "/proc/1/cgroup": "0::/"})
    best = min(_timed(lambda: detect_container(probe=world)) for _ in range(5))
    assert best < 0.02
    detect_container()  # warm the imports (ctypes on Windows)
    real = min(_timed(detect_container) for _ in range(5))
    # Real detection is ~1 ms on Linux; on Windows the Toolhelp process snapshot alone takes ~10 ms with ~400
    # processes (measured 2026-11-29: 16 ms in total). The bound leaves room for slow CI machines.
    assert real < 0.05, real


def _timed(call) -> float:
    start = time.perf_counter()
    call()
    return time.perf_counter() - start


# --- the result object --------------------------------------------------------------------------------------------

def test_every_field_has_one_source_and_the_dict_is_json():
    found = detect_container(channel="gui", probe=make({"CI": "true"}))
    fields = [e.field for e in found.evidence]
    for name in ("os.system", "os.release", "os.distro", "os.machine", "interactive", "host_app", "mode",
                 "channel"):
        assert fields.count(name) == 1, name
    assert all(e.source in ("declared in code", "config file", "env REX_CONTAINER") or
               e.source.startswith("detected: ") for e in found.evidence)
    data = json.loads(json.dumps(found.to_dict()))
    assert data["channel"] == "gui" and data["hints"] == ["ci"]
    assert data["evidence"][0] == {"field": "os.system", "value": "Linux", "source": "detected: uname"}
    assert found.source_of("nothing") == ""


def test_container_is_frozen_and_checks_itself():
    found = detect_container(probe=make())
    with pytest.raises(FrozenInstanceError):
        found.mode = "docker"  # type: ignore[misc]
    good = dict(os=OsInfo(), host_app="unknown", mode="native", hints=(), channel="cli", interactive=False,
                evidence=())
    assert Container(**good) == Container(**good) and hash(Container(**good))
    for change, message in [({"host_app": "emacs"}, "host_app"), ({"mode": "vm"}, "mode"),
                            ({"channel": "x"}, "channel"), ({"interactive": 1}, "bool"),
                            ({"hints": ("vm",)}, "unknown hint")]:
        with pytest.raises(ContainerError, match=message):
            Container(**{**good, **change})


def test_detect_module_tables_are_read_only():
    with pytest.raises(TypeError):
        detect.PARENT_APPS["x"] = "y"  # type: ignore[index]
