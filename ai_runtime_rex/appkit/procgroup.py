# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""One place that makes a child process die with the terminal UI, on every platform (stdlib only).

Windows: no console window for the child (``CREATE_NO_WINDOW``), its own process group, and a job object with
``KILL_ON_JOB_CLOSE``: when the UI process ends for any reason (crash, closed window, kill) Windows closes the job
handle and kills the child and everything it started. POSIX: the child is a new session; ``kill_group`` sends
SIGKILL to the whole group. POSIX has no job object, so a UI that is killed outright leaves no kill switch: the
engine child ends by itself when its stdin reaches EOF (the pipe closes with the UI), and a ``--show-config`` child
ends on its own within its timeout. Any failure to build the job falls back to ``taskkill /T`` in ``kill_group``.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from typing import Any, Optional

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


def popen_kwargs() -> dict[str, Any]:
    """Popen keyword arguments: hidden window and own process group (Windows), own session (POSIX)."""
    if os.name == "nt":
        return {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


class Group:
    """The kill switch of one child: a Windows job object (or nothing) plus the process group of POSIX."""

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self._job: Optional[int] = None
        self._k32: Any = None
        self._join_job()

    def _join_job(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = _extended_limits(ctypes)
            ok = k32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
                                             ctypes.sizeof(info))
            if ok and k32.AssignProcessToJobObject(job, int(getattr(self.proc, "_handle"))):  # noqa: SLF001 - Popen handle
                self._job, self._k32 = job, k32
            else:
                k32.CloseHandle(job)
        except (OSError, AttributeError, ImportError, ValueError):
            self._job = None

    @property
    def has_job(self) -> bool:
        """True when the child is inside a kill-on-close job object (Windows only)."""
        return self._job is not None

    def kill(self) -> None:
        """Kill the child and everything it started; never raises."""
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if sys.platform == "win32":
                self._kill_windows()
            else:
                os.killpg(self.proc.pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            self.proc.kill()

    def _kill_windows(self) -> None:
        if self._job is not None:
            self._k32.TerminateJobObject(self._job, 1)
            return
        system32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")
        subprocess.run([system32, "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True, timeout=10,
                       shell=False, creationflags=CREATE_NO_WINDOW)

    def close(self) -> None:
        """Release the job handle (the child is already dead or was killed; a live child would die here)."""
        if self._job is not None:
            self._k32.CloseHandle(self._job)
            self._job = None


def _extended_limits(ctypes: Any) -> Any:
    """A zeroed JOBOBJECT_EXTENDED_LIMIT_INFORMATION with only KILL_ON_JOB_CLOSE set."""
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    info = Extended()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    return info
