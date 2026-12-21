# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Windows job object for the local bash tool (moved unchanged out of ``tools/bash.py``, cleanup plan step 11).

``bash._WinJob`` and ``bash._CREATE_SUSPENDED`` are the same objects as here.
"""

from __future__ import annotations

from typing import Any

from rexlib.proc import kill_tree


_CREATE_SUSPENDED = 0x00000004
_LIMIT_ACTIVE_PROCESS = 0x00000008  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
ACTIVE_PROCESS_LIMIT = 512  # a fork bomb stops here; a build with many compilers stays far below


def _limit_processes(k32: Any, handle: int, ctypes: Any, wintypes: Any) -> None:
    """Cap the processes alive in the job at ``ACTIVE_PROCESS_LIMIT`` (best effort: no limit if the call fails)."""
    class _Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]
    info = _Basic()
    info.LimitFlags, info.ActiveProcessLimit = _LIMIT_ACTIVE_PROCESS, ACTIVE_PROCESS_LIMIT
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.SetInformationJobObject(handle, 2, ctypes.byref(info), ctypes.sizeof(info))  # JobObjectBasicLimitInformation


class _WinJob:
    """A Windows job object holding one command and all its children (Git Bash detaches background
    processes from the parent/child tree, so ``taskkill /T`` alone misses ``sleep 9 &``).

    The process starts suspended, joins the job, then resumes: nothing escapes before it is in the job.
    Closing the handle does not kill anything (no KILL_ON_JOB_CLOSE): a server the command deliberately
    left running stays, only a timeout ends the job. Any failure falls back to ``kill_tree`` alone.
    """

    def __init__(self, k32: Any, ntdll: Any, handle: int) -> None:
        self._k32, self._ntdll, self._handle = k32, ntdll, handle

    @classmethod
    def create(cls) -> "_WinJob | None":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ntdll = ctypes.WinDLL("ntdll")
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.AssignProcessToJobObject.restype = wintypes.BOOL
            k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k32.TerminateJobObject.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
            ntdll.NtResumeProcess.restype = ctypes.c_long
            handle = k32.CreateJobObjectW(None, None)
            if handle:
                _limit_processes(k32, handle, ctypes, wintypes)
        except (OSError, AttributeError, ImportError):
            return None
        return cls(k32, ntdll, handle) if handle else None

    def adopt(self, proc: Any) -> None:
        ph = int(proc._handle)  # noqa: SLF001 - the Popen process handle (Windows)
        if not self._k32.AssignProcessToJobObject(self._handle, ph):
            self.close()
        if self._ntdll.NtResumeProcess(ph) != 0:  # must run even when it could not join the job
            kill_tree(proc)
            raise OSError("could not start the command (resume failed)")

    def terminate(self) -> None:
        if self._handle:
            self._k32.TerminateJobObject(self._handle, 124)

    def close(self) -> None:
        if self._handle:
            self._k32.CloseHandle(self._handle)
            self._handle = 0
