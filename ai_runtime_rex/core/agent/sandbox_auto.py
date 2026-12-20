# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Sandbox auto bash: the system checks (docs/HOOKS.md). Pure functions with injectable probes, so tests can fake
the machine; the gate calls them once at start and pins the answer.

* ``detect_sandbox``: is rex itself running in a container or in a locked-down WSL? Reads only the system (marker
  files, kernel release, binfmt interop, mounts, uid, sudo), never environment variables.
* ``trust_guard``: the ONE trust rule: the pre_tool hook argv has a fixed shape (``[ABS_EXE]`` or
  ``[ABS_PYTHON, "-I", ABS_SCRIPT]``, then ``--long=value`` options only), is resolved once to absolute paths, and
  every file the decision depends on (programs, script, the config files actually loaded) and all their parent
  folders are owned by root and not group- or other-writable. Ownership, not ``os.access``: the owner of a file can
  always chmod it.
"""

from __future__ import annotations

import functools
import os
import posixpath
import re
import site
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

SANDBOX_MARKERS = ("/.dockerenv", "/run/.containerenv")
OSRELEASE = "/proc/sys/kernel/osrelease"
INTEROP_FILES = ("/proc/sys/fs/binfmt_misc/WSLInterop", "/proc/sys/fs/binfmt_misc/WSLInterop-late")
MOUNTS = "/proc/self/mounts"
WINDOWS_FSTYPES = ("drvfs", "9p")
SUDO_TIMEOUT = 3.0


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


SUDO = "/usr/bin/sudo"  # absolute: a PATH lookup could find a planted program


@functools.cache  # once per process: the call can take up to SUDO_TIMEOUT and every sub-agent builds a gate
def _sudo_passwordless() -> bool:
    """True when ``sudo -n true`` works OR the answer is unknown (timeout, error): unknown counts as unsafe.
    False only when sudo is not installed or says no."""
    try:
        done = subprocess.run([SUDO, "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=SUDO_TIMEOUT, check=False)
    except FileNotFoundError:
        return False
    except (OSError, subprocess.SubprocessError):
        return True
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


def _program(argv: tuple[str, ...], workspace: str) -> Optional[str]:
    """The absolute path of the hook program (a bare name is looked up on PATH, never in the workspace)."""
    from rexlib import proc as procutil
    first = argv[0]
    if os.path.dirname(first):
        return first if os.path.isabs(first) else None
    return procutil.safe_which(first, exclude=(workspace,))


def hook_files(argv: tuple[str, ...], workspace: str) -> list[str]:
    """The program and the existing FILES named by the arguments (absolute, or relative to the workspace): the
    paths a tool must not write. Never a bare folder, so an argument such as ``/`` protects nothing."""
    found = [_program(argv, workspace)] + [a if os.path.isabs(a) else os.path.join(workspace, a)
                                           for a in argv[1:] if a and not a.startswith("-")]
    return [p for p in found if p and os.path.isfile(p)]


_PYTHON = re.compile(r"^python[0-9.]*$")
_INTERPRETERS = re.compile(r"^(python[0-9.]*|pypy[0-9.]*|perl[0-9.]*|ruby[0-9.]*|node(js)?|deno|bun|php[0-9.]*|lua[0-9.]*|"
                           r"tclsh[0-9.]*|java|sh|bash|dash|zsh|ksh|csh|tcsh|fish|pwsh|powershell|env|busybox|xargs|"
                           r"nohup|timeout|time|nice|stdbuf|setsid)$")
_LONG_OPTION = re.compile(r"^--[A-Za-z][A-Za-z0-9-]*(=.*)?$")


def parse_guard_argv(argv: tuple[str, ...], realpath: Callable[[str], str] = os.path.realpath
                     ) -> tuple[Optional[tuple[str, ...]], str]:
    """(resolved argv, "") for the two accepted shapes, else (None, why). Shapes: ``[ABS_EXE, *--opts]`` where the
    program is no interpreter, or ``[ABS_PYTHON, "-I", ABS_SCRIPT, *--opts]``. Paths are resolved here, once; the
    gate then runs exactly these paths, so a later PATH lookup or symlink change cannot swap the guard."""
    def absolute(path: str) -> bool:
        return posixpath.isabs(path) and not path.startswith("-")

    if not argv or not absolute(argv[0]):
        return None, f"hook program {argv[0] if argv else ''!r} is not an absolute path"
    exe = realpath(argv[0])
    names = {posixpath.basename(argv[0]).lower(), posixpath.basename(exe).lower()}
    if _PYTHON.match(posixpath.basename(argv[0]).lower()) and _PYTHON.match(posixpath.basename(exe).lower()):
        if argv[1:2] != ("-I",) or len(argv) < 3 or not absolute(argv[2]):
            return None, "a python guard must be [ABS_PYTHON, \"-I\", ABS_SCRIPT, --long=value ...]"
        head: tuple[str, ...] = (exe, "-I", realpath(argv[2]))
        rest = argv[3:]
    elif any(_INTERPRETERS.match(n) for n in names):
        return None, f"hook program {argv[0]} is an interpreter: only python with -I is accepted"
    else:
        head, rest = (exe,), argv[1:]
    bad = [a for a in rest if not _LONG_OPTION.match(a)]
    if bad:
        return None, f"hook argument {bad[0]!r} is not a --long[=value] option"
    return head + tuple(rest), ""


def trusted_chain(path: str, stat_fn: Callable[[str], Any] = os.stat,
                  geteuid: Optional[Callable[[], int]] = None) -> str:
    """"" when ``path`` and every parent folder up to ``/`` is owned by root and not group- or other-writable
    (like OpenSSH StrictModes), else the exact path and reason. If rex itself runs as root nothing is out of its
    reach, so that fails first."""
    getter = geteuid if geteuid is not None else getattr(os, "geteuid", None)
    if getter is None or getter() == 0:
        return "rex runs as root (or not on Linux): root-owned files are not out of its reach"
    current = path
    while True:
        try:
            info = stat_fn(current)
        except OSError:
            return f"{current}: cannot be read"
        if info.st_uid != 0:
            return f"{current}: owned by uid {info.st_uid}, not root"
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return f"{current}: group- or other-writable"
        parent = posixpath.dirname(current)
        if parent == current:
            return ""
        current = parent


MINIMAL_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": "/"}
_DANGEROUS_ENV = ("BASH_ENV", "ENV")


def bad_environment(environ: Optional[Any] = None) -> Optional[str]:
    """The name of a variable in rex's own environment that loads code into rex or its children (LD_*, PYTHON*,
    BASH_ENV, ENV), else None. They already act inside rex, so nothing rex checks afterwards can be trusted."""
    for name in (os.environ if environ is None else environ):
        if name.startswith(("LD_", "PYTHON")) or name in _DANGEROUS_ENV:
            return name
    return None


def rex_code_paths(user_site: Optional[str] = None, user_site_exists: Callable[[str], bool] = os.path.isdir,
                   no_user_site: Optional[bool] = None) -> list[str]:
    """What rex's verdict runs on: its own package folder and the vendored libraries actually imported, its Python,
    and the user site-packages folder when Python loads it. All must obey the trust rule in auto mode."""
    found = [os.path.dirname(os.path.realpath(sys.modules[name].__file__ or ""))
             for name in ("ai_runtime_rex", "kikolib", "rexlib") if getattr(sys.modules.get(name), "__file__", None)]
    found.append(os.path.realpath(sys.executable))
    skip = sys.flags.no_user_site if no_user_site is None else no_user_site
    site_dir = user_site if user_site is not None else site.getusersitepackages()
    if not skip and site_dir and user_site_exists(site_dir):
        found.append(site_dir)
    return found


def _option_paths(commands: list[tuple[str, ...]], realpath: Callable[[str], str]) -> tuple[list[str], str]:
    """Paths named by ``--name=value`` option values (they must obey the rule too), and why not when a value looks
    like a path but is not absolute (``~``, relative)."""
    found: list[str] = []
    for command in commands:
        for arg in command:
            value = arg.split("=", 1)[1] if arg.startswith("--") and "=" in arg else ""
            if value.startswith("~") or ("/" in value and not posixpath.isabs(value)):
                return [], f"option value {value!r} is a relative or ~ path: use an absolute path"
            if posixpath.isabs(value):
                found.append(realpath(value))
    return found, ""


def trust_guard(hooks: Any, sources: Any, stat_fn: Callable[[str], Any] = os.stat,
                realpath: Callable[[str], str] = os.path.realpath,
                geteuid: Optional[Callable[[], int]] = None,
                extra: Iterable[str] = ()) -> tuple[bool, str, Optional[list[tuple[str, ...]]]]:
    """(ok, why, resolved commands): the one trust rule for sandbox auto bash. ``sources`` are the config files
    actually loaded (config.yaml, .env); ``extra`` more files the verdict runs on (rex's code, see
    ``rex_code_paths``). The commands are what the gate must run, in place of the configured ones."""
    commands: list[tuple[str, ...]] = []
    depends: list[str] = [realpath(str(p)) for p in sources]
    if not depends:
        return False, "no config file in use: the flag must come from a root-owned config.yaml", None
    for hook in getattr(hooks, "pre_tool", []):
        resolved, why = parse_guard_argv(tuple(hook.command), realpath)
        if resolved is None:
            return False, why, None
        commands.append(resolved)
        depends += [a for a in resolved if posixpath.isabs(a)]
    values, why = _option_paths(commands, realpath)
    if why:
        return False, why, None
    for path in depends + values + list(extra):
        why = trusted_chain(path, stat_fn, geteuid)
        if why:
            return False, why, None
    return True, "", commands
