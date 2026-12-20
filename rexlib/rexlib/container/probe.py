# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""What detection may look at, behind one injectable ``Probe``: environment, a few small files, parent process
names, the OS name and the standard streams. No network, no subprocess; every reader returns a neutral value
instead of raising (best-effort: a hint, never a security fact).

Parent process names: Linux reads ``/proc/<pid>/stat`` and ``/proc/<pid>/comm``; Windows walks a
``CreateToolhelp32Snapshot`` process list through ``ctypes``; other systems give ``()``.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

MAX_FILE_BYTES = 64 * 1024
MAX_PARENTS = 6


def read_regular(path: str | os.PathLike[str], limit: int = MAX_FILE_BYTES) -> bytes | None:
    """The first ``limit`` bytes of a REGULAR file, ``None`` when it is missing, unreadable or something else. Opened
    with ``O_NONBLOCK`` (where the OS has it) and checked with ``fstat`` before reading, so a FIFO or device put in
    place of the file can never block detection."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except (OSError, ValueError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks: list[bytes] = []
        left = limit
        while left > 0:
            chunk = os.read(fd, left)
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def read_text(path: str) -> str | None:
    """The first ``MAX_FILE_BYTES`` of a regular text file, ``None`` when it is missing, unreadable or not regular."""
    data = read_regular(path)
    return None if data is None else data.decode("utf-8", errors="replace")


def walk_parents(table: Mapping[int, tuple[int, str]], pid: int, limit: int = MAX_PARENTS) -> tuple[str, ...]:
    """Names of the ancestors of ``pid`` (nearest first) from ``pid -> (parent pid, name)``; stops at a loop."""
    names: list[str] = []
    seen = {pid}
    current = pid
    while len(names) < limit and current in table:
        parent = table[current][0]
        if parent in seen or parent not in table:
            break
        names.append(table[parent][1])
        seen.add(parent)
        current = parent
    return tuple(names)


def linux_parents(read_file: Callable[[str], str | None], pid: int, limit: int = MAX_PARENTS) -> tuple[str, ...]:
    """Ancestor names of ``pid`` from ``/proc`` (``comm``, at most 15 characters), nearest first."""
    names: list[str] = []
    seen = {pid}
    current = pid
    while len(names) < limit:
        stat = read_file(f"/proc/{current}/stat") or ""
        fields = stat.rpartition(")")[2].split()
        if len(fields) < 2 or not fields[1].isdigit():
            break
        parent = int(fields[1])
        if parent <= 0 or parent in seen:
            break
        comm = (read_file(f"/proc/{parent}/comm") or "").strip()
        if not comm:
            break
        names.append(comm)
        seen.add(parent)
        current = parent
    return tuple(names)


def windows_parents(limit: int = MAX_PARENTS) -> tuple[str, ...]:
    """Ancestor executable names of this process (nearest first) from a Toolhelp process snapshot; ``()`` on any
    failure. A fresh ``WinDLL`` object is used, so no shared ``ctypes.windll`` function is changed. Windows reuses
    the PID of an exited parent, so the walk may name an unrelated process: a hint, nothing more."""
    try:
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = (("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260))

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined, unused-ignore]
        snapshot, first, following, close = (kernel32.CreateToolhelp32Snapshot, kernel32.Process32FirstW,
                                             kernel32.Process32NextW, kernel32.CloseHandle)
        snapshot.restype, snapshot.argtypes = wintypes.HANDLE, (wintypes.DWORD, wintypes.DWORD)
        for function in (first, following):
            function.restype, function.argtypes = wintypes.BOOL, (wintypes.HANDLE, ctypes.POINTER(Entry))
        close.restype, close.argtypes = wintypes.BOOL, (wintypes.HANDLE,)
        handle = snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not handle or handle == wintypes.HANDLE(-1).value:
            return ()
        table: dict[int, tuple[int, str]] = {}
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            ok = first(handle, ctypes.byref(entry))
            while ok:
                table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), str(entry.szExeFile))
                ok = following(handle, ctypes.byref(entry))
        finally:
            close(handle)
        return walk_parents(table, os.getpid(), limit)
    except Exception:  # best-effort hint: never raise
        return ()


def real_parents(platform: str) -> tuple[str, ...]:
    """Ancestor process names of this process on ``platform`` (``sys.platform``), ``()`` when unknown."""
    try:
        if platform == "win32":
            return windows_parents()
        if platform.startswith("linux"):
            return linux_parents(read_text, os.getpid())
    except Exception:  # best-effort hint: never raise
        pass
    return ()


def real_uname(platform: str, env: Mapping[str, str]) -> tuple[str, str, str]:
    """``(system, release, machine)`` without the ``platform`` module (on Windows it may start ``cmd /c ver`` or
    a slow WMI query): ``sys.getwindowsversion`` on Windows, ``os.uname`` elsewhere."""
    try:
        if platform == "win32":
            version = sys.getwindowsversion()  # type: ignore[attr-defined, unused-ignore]
            major, build = int(version.major), int(version.build)
            release = "11" if major == 10 and build >= 22000 else str(major)
            machine = env.get("PROCESSOR_ARCHITEW6432") or env.get("PROCESSOR_ARCHITECTURE") or "unknown"
            return "Windows", f"{release} (build {build})", machine
        name = os.uname()  # type: ignore[attr-defined, unused-ignore]
        return str(name.sysname), str(name.release), str(name.machine)
    except Exception:  # best-effort hint: never raise
        return "unknown", "unknown", "unknown"


def _no_parents() -> tuple[str, ...]:
    return ()


def _no_uname() -> tuple[str, str, str]:
    return "unknown", "unknown", "unknown"


def _no_file(path: str) -> str | None:
    return None


@dataclass(frozen=True)
class Probe:
    """Everything detection reads; tests pass their own. ``env``: the environment; ``platform``: ``sys.platform``;
    ``read_file(path)``: text or ``None``; ``parents()``: ancestor process names, nearest first; ``uname()``:
    ``(system, release, machine)``; ``streams``: ``(stdin, stdout)`` for ``isatty``. The defaults read nothing."""
    env: Mapping[str, str] = field(default_factory=dict)
    platform: str = "linux"
    read_file: Callable[[str], str | None] = _no_file
    parents: Callable[[], tuple[str, ...]] = _no_parents
    uname: Callable[[], tuple[str, str, str]] = _no_uname
    streams: tuple[object, ...] = ()

    @classmethod
    def real(cls) -> Probe:
        """The probe of this process: ``os.environ``, the real files, parents, OS and ``sys.stdin``/``stdout``."""
        env, platform = os.environ, sys.platform
        return cls(env=env, platform=platform, read_file=read_text, parents=lambda: real_parents(platform),
                   uname=lambda: real_uname(platform, env), streams=(sys.stdin, sys.stdout))
