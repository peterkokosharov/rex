# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Detection rules of ``rexlib.container``: each returns a value and the ``"detected: ..."`` source that gave it.

Only a ``Probe`` is read (environment, a few files, parent process names, OS name, ``isatty``). A source never
repeats a raw environment value: it says "is set", or names a value only after it matched a fixed known one
(``TERM_PROGRAM=vscode``). These are HINTS: never use them for a security decision.
"""

from __future__ import annotations

from types import MappingProxyType

from .model import DETECTED, UNKNOWN, Evidence, OsInfo
from .probe import Probe

JETBRAINS = "JetBrains-JediTerm"
TERM_PROGRAMS: MappingProxyType[str, str] = MappingProxyType({
    "vscode": "vscode", "Apple_Terminal": "apple-terminal", "iTerm.app": "iterm", "tmux": "tmux"})
# lower-case executable name without ".exe" -> host_app (JetBrains IDEs all use the JediTerm terminal)
PARENT_APPS: MappingProxyType[str, str] = MappingProxyType({
    **dict.fromkeys(("idea", "idea64", "pycharm", "pycharm64", "webstorm64", "goland64", "clion64", "rider64",
                     "phpstorm64", "rubymine64", "datagrip64"), "intellij"),
    **dict.fromkeys(("code", "code - insiders", "codium", "code helper"), "vscode"),
    # conhost.exe and OpenConsole.exe are never ancestors: the classic console host is a child of the console
    # program and Windows Terminal's ConPTY host a sibling (the shell's parent is WindowsTerminal.exe); conhost is
    # inferred in host_app() instead.
    "windowsterminal": "windows-terminal", "sshd": "ssh", "tmux": "tmux", "tmux: server": "tmux", "screen": "screen",
    "iterm2": "iterm"})
CGROUP_WORDS = ("docker", "containerd", "kubepods")
OS_RELEASE = ("/etc/os-release", "/usr/lib/os-release")


def _set(probe: Probe, name: str) -> bool:
    return bool(probe.env.get(name))


def host_app(probe: Probe, interactive: bool) -> tuple[str, str]:
    """``(host_app, source)``: multiplexers first (closest to the process), then the terminal or IDE, then ssh,
    then the parent processes; a Windows console without ``WT_SESSION`` is ``conhost``."""
    env = probe.env
    if _set(probe, "TMUX"):
        return "tmux", DETECTED + "TMUX is set"
    if _set(probe, "STY"):
        return "screen", DETECTED + "STY is set"
    if env.get("TERMINAL_EMULATOR") == JETBRAINS:
        return "intellij", DETECTED + f"TERMINAL_EMULATOR={JETBRAINS}"
    program = env.get("TERM_PROGRAM", "")
    if program in TERM_PROGRAMS:
        return TERM_PROGRAMS[program], DETECTED + f"TERM_PROGRAM={program}"
    if _set(probe, "WT_SESSION"):
        return "windows-terminal", DETECTED + "WT_SESSION is set"
    for name in ("SSH_CONNECTION", "SSH_TTY"):
        if _set(probe, name):
            return "ssh", DETECTED + f"{name} is set"
    for parent in probe.parents():
        key = str(parent).lower().removesuffix(".exe")
        if key in PARENT_APPS:
            return PARENT_APPS[key], DETECTED + f"parent process {key}"
    if probe.platform == "win32" and interactive and not program:
        return "conhost", DETECTED + "Windows console without WT_SESSION or TERM_PROGRAM"
    return UNKNOWN, DETECTED + "no host hint"


def _cgroup_word(probe: Probe) -> str:
    text = probe.read_file("/proc/1/cgroup") or ""
    return next((word for word in CGROUP_WORDS if word in text), "")


def mode(probe: Probe) -> tuple[str, str, list[tuple[str, str]]]:
    """``(mode, source, [(hint, source)])`` for native, docker (any OCI container) and sandbox; extra hints for
    wsl, ci, codespaces, flatpak and podman. ``embedded`` is never detected (only declared)."""
    env, hints = probe.env, _hints(probe)
    posix = probe.platform != "win32"
    if probe.platform == "win32" and env.get("USERNAME", "").lower() == "wdagutilityaccount":
        return "sandbox", DETECTED + "USERNAME=WDAGUtilityAccount (Windows Sandbox)", hints
    if posix and probe.read_file("/.flatpak-info") is not None:
        return "sandbox", DETECTED + "/.flatpak-info", hints + [("flatpak", DETECTED + "/.flatpak-info")]
    if posix and probe.read_file("/run/.containerenv") is not None:
        return "docker", DETECTED + "/run/.containerenv", hints + [("podman", DETECTED + "/run/.containerenv")]
    if env.get("container") == "podman":
        return "docker", DETECTED + "container=podman", hints + [("podman", DETECTED + "container=podman")]
    if posix and probe.read_file("/.dockerenv") is not None:
        return "docker", DETECTED + "/.dockerenv", hints
    word = _cgroup_word(probe) if posix else ""
    if word:
        return "docker", DETECTED + f"/proc/1/cgroup names {word}", hints
    if env.get("container") == "docker":
        return "docker", DETECTED + "container=docker", hints
    return "native", DETECTED + "no container or sandbox sign", hints


def _hints(probe: Probe) -> list[tuple[str, str]]:
    env, found = probe.env, []
    if _set(probe, "WSL_DISTRO_NAME"):
        found.append(("wsl", DETECTED + "WSL_DISTRO_NAME is set"))
    if env.get("CI", "").lower() not in ("", "0", "false", "no"):
        found.append(("ci", DETECTED + "CI is set"))
    elif env.get("GITHUB_ACTIONS") == "true":
        found.append(("ci", DETECTED + "GITHUB_ACTIONS=true"))
    if env.get("CODESPACES") == "true":
        found.append(("codespaces", DETECTED + "CODESPACES=true"))
    return found


def interactive(probe: Probe) -> tuple[bool, str]:
    """``(True, ...)`` when every stream of ``probe.streams`` (stdin, stdout) is a terminal."""
    if not probe.streams:
        return False, DETECTED + "no standard streams"
    for number, stream in enumerate(probe.streams):
        name = ("stdin", "stdout")[number] if number < 2 else f"stream {number}"
        try:
            tty = bool(stream is not None and stream.isatty())  # type: ignore[attr-defined]
        except (AttributeError, OSError, ValueError):
            tty = False
        if not tty:
            return False, DETECTED + f"{name} is not a terminal"
    return True, DETECTED + "stdin and stdout are terminals"


def os_info(probe: Probe) -> tuple[OsInfo, list[Evidence]]:
    """``OsInfo`` and its evidence; ``distro`` from ``/etc/os-release`` (or ``/usr/lib/os-release``)."""
    system, release, machine = (_short(str(v)) or UNKNOWN for v in probe.uname())
    distro, source = UNKNOWN, DETECTED + "no os-release file"
    for path in (OS_RELEASE if probe.platform != "win32" else ()):
        text = probe.read_file(path)
        if text is not None:
            distro, source = _distro(text), DETECTED + path
            break
    info = OsInfo(system=system, release=release, distro=distro, machine=machine)
    return info, [Evidence("os.system", system, DETECTED + "uname"), Evidence("os.release", release,
                  DETECTED + "uname"), Evidence("os.distro", distro, source),
                  Evidence("os.machine", machine, DETECTED + "uname")]


def _distro(text: str) -> str:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.isidentifier():
            values[key] = value.strip().strip("\"'")
    name = values.get("PRETTY_NAME") or " ".join(v for v in (values.get("NAME"), values.get("VERSION_ID")) if v)
    return _short(name) or UNKNOWN


def _short(text: str, limit: int = 80) -> str:
    """Printable text cut to ``limit`` characters (file and environment values are not trusted)."""
    clean = "".join(ch for ch in text if ch.isprintable()).strip()
    return clean[:limit]
