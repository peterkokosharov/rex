# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The one place that starts subprocesses: no shell, stdin closed, timeout, no console window."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import NamedTuple

MAX_OUTPUT = 64 * 1024

#: Harmless to tools that do not know them. Version commands must not update, phone home or nag.
ENV_ADDITIONS = {
    "CHECKPOINT_DISABLE": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
    "HOMEBREW_NO_AUTO_UPDATE": "1", "GOTOOLCHAIN": "local", "NO_UPDATE_NOTIFIER": "1",
    "AZURE_CORE_COLLECT_TELEMETRY": "0", "PYTHONIOENCODING": "utf-8", "WSL_UTF8": "1",
}

#: Programs that are never run, whatever a catalog row says: they may start a daemon, open a
#: window or a dialog, or use the network.
NEVER_RUN = frozenset({
    "gradle", "gradlew", "mvn", "mvnw", "sbt", "bazel", "bazelisk", "adb", "emulator", "code",
    "explorer", "start", "open", "xcrun", "xcodebuild", "winget", "brew", "rustup", "sdk",
    "kotlin", "minikube", "colima", "msedge", "chrome", "google-chrome", "chromium", "firefox",
})


class RunResult(NamedTuple):
    returncode: int | None
    stdout: str
    stderr: str


def program_name(argv0: str) -> str:
    name = argv0.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def forbidden(argv: list[str]) -> str | None:
    """Reason why ``argv`` must not be run, or None."""
    name = program_name(argv[0])
    if name in NEVER_RUN:
        return f"{name} is on the never-run list"
    if name == "podman" and argv[1:] == ["machine", "list", "--format", "json"]:
        return None          # lists the machine definitions; starts nothing
    if name in ("docker", "podman") and argv[1:] != ["--version"]:
        return f"{name}: only the client version may be read"
    if name == "wsl" and not _wsl_allowed(argv[1:]):
        return "wsl: only the list, status and version queries and a read-only probe in a running distro"
    return None


def _wsl_allowed(args: list[str]) -> bool:
    """``wsl`` may list distros, show its status and version, or run ONE ``sh -c`` script in a named
    distro (the caller only names distros that are already running). Never --shutdown, --terminate,
    --update, --install, --import, --unregister, --set-*, or a plain ``wsl`` (which boots the default)."""
    if args in (["-l", "-v"], ["--list", "--verbose"], ["--status"], ["--version"], ["-l", "-q"]):
        return True
    return (len(args) == 6 and args[0] == "-d" and not args[1].startswith("-") and args[2] == "--"
            and args[3:5] == ["sh", "-c"])


def default_runner(argv: list[str], timeout: float) -> RunResult:
    """Run ``argv``; raises ``subprocess.TimeoutExpired`` / ``OSError``, callers handle both."""
    reason = forbidden(argv)
    if reason:
        raise PermissionError(reason)
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          env={**os.environ, **ENV_ADDITIONS}, shell=False, **kwargs)
    return RunResult(done.returncode, _text(done.stdout), _text(done.stderr))


def _text(data: bytes | None) -> str:
    data = (data or b"")[:MAX_OUTPUT]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or data[1:6:2] == b"\x00\x00\x00":   # wsl.exe prints UTF-16
        return data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le",
                           errors="replace").lstrip("\ufeff")
    return data.decode("utf-8", errors="replace")
