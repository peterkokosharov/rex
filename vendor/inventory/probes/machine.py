# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Machine facts (design 3.1). RAM readers are injectable per OS; every probe returns None, never raises."""

from __future__ import annotations

import ctypes
import getpass
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Callable, Mapping

from .runner import RunResult

Reader = Callable[[], "int | None"]


class MEMORYSTATUSEX(ctypes.Structure):
    """Win32 MEMORYSTATUSEX (sysinfoapi.h): two DWORDs, then seven DWORDLONGs."""

    _fields_ = [
        ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def windows_ram_mb(kernel32=None) -> int | None:
    """Total physical RAM via GlobalMemoryStatusEx; None if the call fails."""
    if kernel32 is None:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)) or not mem.ullTotalPhys:
        return None
    return mem.ullTotalPhys // (1024 * 1024)


def linux_ram_mb(path: str = "/proc/meminfo") -> int | None:
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    return None


def darwin_ram_mb(runner: Callable[[list[str], float], RunResult]) -> int | None:
    out = runner(["sysctl", "-n", "hw.memsize"], 2.0).stdout
    return int(out.strip()) // (1024 * 1024)


def default_readers(runner: Callable[[list[str], float], RunResult]) -> dict[str, Reader]:
    return {"Windows": windows_ram_mb, "Linux": linux_ram_mb, "Darwin": lambda: darwin_ram_mb(runner)}


def ram_mb(system: str | None = None, readers: Mapping[str, Reader] | None = None) -> int | None:
    """RAM in MB for ``system`` (``platform.system()`` names); None on any failure or nonsense."""
    from .runner import default_runner
    table = default_readers(default_runner) if readers is None else readers
    reader = table.get(system or platform.system())
    if reader is None:
        return None
    try:
        value = reader()
    except Exception:  # noqa: BLE001 - a probe never raises
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _safe(call: Callable[[], object]):
    try:
        return call()
    except Exception:  # noqa: BLE001
        return None


def disk_free_gb(path: str | Path | None = None) -> float | None:
    target = str(path or Path.home())
    usage = _safe(lambda: shutil.disk_usage(target))
    return round(usage.free / 1024 ** 3, 1) if usage else None


def machine_facts(*, ram_readers: Mapping[str, Reader] | None = None,
                  disk_path: str | Path | None = None) -> dict:
    """This machine's row. ``name`` and ``user_name`` are real (they key the db row); output meant
    to be shared goes through ``privacy.Scrubber``."""
    return {
        "name": _safe(platform.node) or "unknown",
        "os": _safe(platform.system) or sys.platform,
        "os_version": _safe(lambda: f"{platform.release()} ({platform.version()})"),
        "arch": _safe(platform.machine) or None,
        "python": platform.python_version(),
        "python_path": sys.executable or None,
        "user_name": _safe(getpass.getuser),
        "cores": os.cpu_count(),
        "ram_mb": ram_mb(readers=ram_readers),
        "disk_free_gb": disk_free_gb(disk_path),
    }
