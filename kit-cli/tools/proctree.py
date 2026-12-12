#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Watch every process a pytest child starts; anything still alive after the child ended is RED. KIT-OWNED.

What and why: red-team 5 (2026-12-05) left a detached grandchild behind (stdout and stderr on /dev/null, the result
pipe not inherited) that slept and wrote a file after the gate had printed OK. Pipes cannot see such a process, so
kit-cli/tools/run_pytest.py (the parent) puts the child's whole process tree under watch BEFORE it starts the child:
  Windows  the parent puts ITSELF into a new job object (ctypes, kit only); every process started below it joins
           the job and cannot break away (no JOB_OBJECT_LIMIT_BREAKAWAY_OK). After the child exited, the job's
           process list minus the parent = survivors; each is terminated.
  Linux    the parent becomes a child subreaper (prctl PR_SET_CHILD_SUBREAPER, ctypes): an orphaned descendant,
           even one that called setsid() or double-forked, is re-parented to it. The child runs in its own process
           group (start_new_session). Survivors = live processes whose parent is the runner, plus the child's
           group; each is killed (SIGKILL), zombies are reaped.
  other    (macOS) the child's process group only: a descendant that left the group with setsid() is not seen
           (documented limit, kit-cli/HANDOFF.md section 7).
Standard library only (ctypes is allowed in the kit, never in executor code: rule G2).
"""
import os
import signal
import sys
import time


class Watch:
    def __init__(self) -> None:
        self.ok, self.why, self.job, self.k32 = True, "", None, None
        if os.name == "nt":
            self._job_start()
        elif sys.platform.startswith("linux"):
            self._subreaper()

    # -- start -------------------------------------------------------------------------------------------------
    def _job_start(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                      wintypes.DWORD, ctypes.c_void_p]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            job = k32.CreateJobObjectW(None, None)
            if not job or not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
                self.ok, self.why = False, f"job object: Windows error {ctypes.get_last_error()}"
                return
            self.job, self.k32 = job, k32
        except (OSError, AttributeError) as exc:
            self.ok, self.why = False, f"job object: {exc}"

    def _subreaper(self) -> None:
        try:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.prctl(36, 1, 0, 0, 0) != 0:          # PR_SET_CHILD_SUBREAPER
                self.ok, self.why = False, f"prctl(PR_SET_CHILD_SUBREAPER): errno {ctypes.get_errno()}"
        except (OSError, AttributeError) as exc:
            self.ok, self.why = False, f"prctl: {exc}"

    def popen_kw(self) -> dict:
        return {} if os.name == "nt" else {"start_new_session": True}

    # -- after the child ended ---------------------------------------------------------------------------------
    def survivors(self, child_pid: int) -> list[int]:
        """Live descendants of the child after it ended (asked twice: a process that is just exiting is no
        survivor)."""
        left = self._live(child_pid)
        if left:
            time.sleep(0.5)
            left = self._live(child_pid)
        return left

    def _live(self, child_pid: int) -> list[int]:
        if self.job is not None:
            return self._job_pids()
        if os.name == "nt":
            return []
        # reap first: an orphan that already EXITED was re-parented to this subreaper and stays a zombie until
        # waited for; a zombie still counts as a member of the child's process group (killpg(pgid, 0) succeeds), so
        # without this a finished helper process looked like a survivor (K1c Mint run: "pids [-15107]")
        self._reap()
        pids = set(self._linux_children()) if sys.platform.startswith("linux") else set()
        try:
            os.killpg(child_pid, 0)
            pids.add(-child_pid)                         # the child's process group still has a member
        except OSError:
            pass
        return sorted(pids)

    def _job_pids(self) -> list[int]:
        import ctypes
        from ctypes import wintypes

        class PidList(ctypes.Structure):
            _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * 512)]
        buf = PidList()
        self.k32.QueryInformationJobObject(self.job, 3, ctypes.byref(buf), ctypes.sizeof(buf), None)
        me = os.getpid()
        pids = [int(buf.ids[i]) for i in range(min(buf.listed, 512)) if int(buf.ids[i]) != me]
        return pids if buf.assigned <= buf.listed else pids + [0] * (buf.assigned - buf.listed)

    @staticmethod
    def _linux_children() -> list[int]:
        """Live (not zombie) processes whose parent is this runner (re-parented to it as subreaper)."""
        me, out = os.getpid(), []
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/stat", encoding="ascii", errors="replace") as f:
                    fields = f.read().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            if len(fields) > 1 and fields[1] == str(me) and fields[0] != "Z":
                out.append(int(d))
        return out

    def kill(self, child_pid: int, pids: list[int]) -> None:
        for _ in range(5):                               # killed ones may leave re-parented children behind
            for pid in pids:
                self._kill_one(child_pid, pid)
            self._reap()
            time.sleep(0.2)
            pids = self._live(child_pid)
            if not pids:
                return

    def _kill_one(self, child_pid: int, pid: int) -> None:
        if self.job is not None:
            h = self.k32.OpenProcess(1, False, pid) if pid > 0 else None     # PROCESS_TERMINATE
            if h:
                self.k32.TerminateProcess(h, 1)
                self.k32.CloseHandle(h)
            return
        try:
            if pid < 0:
                os.killpg(-pid, signal.SIGKILL)
            elif pid > 0:
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    @staticmethod
    def _reap() -> None:
        if os.name == "nt":
            return
        try:
            while os.waitpid(-1, os.WNOHANG)[0] > 0:
                pass
        except ChildProcessError:
            pass
