# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Sandbox auto bash: the system checks (docs/HOOKS.md). Pure functions with injectable probes, so tests can fake
the machine; the gate calls them once at start and pins the answer.

* ``detect_sandbox``: is rex itself running in a container or in a locked-down WSL? Reads only the system (marker
  files, kernel release, binfmt interop, mounts, uid, sudo), never environment variables.
* ``guard_hooks_protected``: are the pre_tool hook scripts out of the agent's reach?
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

SANDBOX_MARKERS = ("/.dockerenv", "/run/.containerenv")
OSRELEASE = "/proc/sys/kernel/osrelease"
INTEROP_FILES = ("/proc/sys/fs/binfmt_misc/WSLInterop", "/proc/sys/fs/binfmt_misc/WSLInterop-late")
MOUNTS = "/proc/self/mounts"
WINDOWS_FSTYPES = ("drvfs", "9p")
SUDO_TIMEOUT = 3.0


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _sudo_passwordless() -> bool:
    """True when ``sudo -n true`` succeeds (the user can become root without a password)."""
    try:
        done = subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=SUDO_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _mount_roots(text: str) -> list[str]:
    roots: list[str] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] in WINDOWS_FSTYPES:
            roots.append(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[1]))
    return sorted(set(roots))


def _container_marker(lstat: Callable[[str], Any]) -> Optional[str]:
    for marker in SANDBOX_MARKERS:
        try:
            info = lstat(marker)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_uid == 0:  # a symlink or a file of a normal user proves nothing
            return marker
    return None


def _wsl_lockdown(read_text: Callable[[str], str], geteuid: Optional[Callable[[], int]],
                  sudo_nopasswd: Callable[[], bool]) -> tuple[bool, str]:
    """(ok, why) for a WSL kernel: Windows interop must be off, and rex must not be able to become root."""
    for path in INTEROP_FILES:
        try:
            lines = read_text(path).splitlines()
        except OSError:
            continue  # absent: interop is not registered
        first = lines[0].strip().lower() if lines else ""  # an empty file is not "disabled": fail closed
        if first != "disabled":
            return False, f"WSL Windows interop is enabled ({path}); set [interop] enabled=false in /etc/wsl.conf"
    if geteuid is not None and geteuid() == 0:
        return False, "WSL, but rex runs as root"
    if sudo_nopasswd():
        return False, "WSL, but passwordless sudo is available (sudo -n true works)"
    return True, "WSL, interop off, not root"


def detect_sandbox(platform: Optional[str] = None, lstat: Callable[[str], Any] = os.lstat,
                   read_text: Optional[Callable[[str], str]] = None, geteuid: Optional[Callable[[], int]] = None,
                   sudo_nopasswd: Optional[Callable[[], bool]] = None) -> tuple[bool, str]:
    """(True, why) in a Linux container or a locked-down WSL; (False, why not) otherwise.

    Container: ``/.dockerenv`` or ``/run/.containerenv`` is a regular file owned by root. WSL: the kernel release
    says microsoft/wsl AND Windows interop is off (WSLInterop binfmt missing or its first line "disabled") AND rex
    is not root AND ``sudo -n true`` fails. Windows drive mounts (drvfs / 9p) are allowed in WSL, but the answer
    names their roots ("guard must deny: ...") so the owner can check the guard hook against them. Always False off
    Linux; environment variables are never consulted. The probes are parameters so tests can fake them.
    """
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return False, f"not Linux ({platform})"
    marker = _container_marker(lstat)
    if marker:
        return True, f"container marker {marker}"
    reader = read_text or _read
    try:
        release = reader(OSRELEASE).lower()
    except (OSError, ValueError):
        release = ""
    if "microsoft" not in release and "wsl" not in release:
        return False, "no container marker and not WSL"
    getter = geteuid if geteuid is not None else getattr(os, "geteuid", None)
    ok, why = _wsl_lockdown(reader, getter, sudo_nopasswd or _sudo_passwordless)
    if not ok:
        return False, why
    try:
        roots = _mount_roots(reader(MOUNTS))
    except (OSError, ValueError):
        roots = []
    if roots:
        return True, f"{why}; Windows drives mounted at {', '.join(roots)}: guard must deny: {', '.join(roots)}"
    return True, f"{why}; no Windows drives mounted"


def _writable(path: str) -> bool:
    return os.access(path, os.W_OK)


def _is_inside(path: str, folder: str) -> bool:
    p, f = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(folder))
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _hook_paths(argv: tuple[str, ...], workspace: str) -> list[tuple[str, bool]]:
    """(path, was_relative) for the program and every argument that names an existing file or looks like a path."""
    from .. import procutil
    found: list[tuple[str, bool]] = []
    first = argv[0]
    if os.path.dirname(first):
        found.append((first, not os.path.isabs(first)))
    else:
        resolved = procutil.safe_which(first, exclude=(workspace,))
        if resolved:
            found.append((resolved, False))
    for arg in argv[1:]:
        if arg.startswith("-") or not arg:
            continue
        looks_like_path = os.sep in arg or "/" in arg
        if os.path.isabs(arg) and (looks_like_path and os.path.exists(arg)):
            found.append((arg, False))
        elif not os.path.isabs(arg) and (os.path.exists(os.path.join(workspace, arg)) or looks_like_path):
            found.append((arg, True))
    return found


def guard_hooks_protected(hooks: Any, workspace: str,
                          writable: Callable[[str], bool] = _writable) -> tuple[bool, str]:
    """(True, "") when every ``pre_tool`` hook program and script path is absolute, outside the workspace and not
    writable (nor its folder) by the current user; else (False, why). A guard the agent can rewrite is no guard."""
    ws = os.path.realpath(workspace or ".")
    for hook in getattr(hooks, "pre_tool", []):
        for path, relative in _hook_paths(tuple(hook.command), ws):
            if relative:
                return False, f"guard hook path is relative ({path}); use an absolute path outside the workspace"
            if _is_inside(path, ws):
                return False, f"guard hook {path} is inside the workspace"
            for target in (path, os.path.dirname(path)):
                if writable(target):
                    return False, f"guard hook {path} is writable by the agent ({target})"
    return True, ""
