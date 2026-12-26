# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""The engine volume of one guard copy session: create, fill from a tar stream, remove, sweep old ones.

The volume (label ``ai-rex.copy=1``, name ``rex-copy-<pid>-<n>``) lives inside the engine's VM. It is filled by a
throw-away container that runs ``tar -x`` as uid 1000 on the stream rex writes; nothing of the host is mounted.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from typing import Any, Callable

LABEL = "ai-rex.copy=1"
_NAME = re.compile(r"^rex-copy-(\d+)-\d+(-state)?$")
STATE_DIR = "/var/lib/rex-copy"  # in the container: the manifest volume, not under /workspace
_PROCESS_QUERY_LIMITED = 0x1000
_STILL_ACTIVE = 259


class CopyError(RuntimeError):
    """A copy-mode step failed; the message says what to do."""


def volume_name(pid: int | None = None, number: int = 1, state: bool = False) -> str:
    """``rex-copy-<pid>-<n>`` (the workspace copy) or, with ``state``, ``...-state`` (the manifest of the sync)."""
    return f"rex-copy-{pid if pid is not None else os.getpid()}-{number}" + ("-state" if state else "")


def pid_alive(pid: int) -> bool:
    """True when process ``pid`` exists (a pid that cannot be checked counts as alive: its volume stays)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _pid_alive_windows(pid: int) -> bool:
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return bool(kernel32.GetLastError() != 87)  # ERROR_INVALID_PARAMETER: no such process
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _run(engine: str, args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([engine, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise CopyError(f"container engine call failed: {e}") from None


def create_volume(engine: str, name: str) -> None:
    done = _run(engine, ["volume", "create", "--label", LABEL, name])
    if done.returncode != 0:
        raise CopyError(f"cannot create the copy volume {name}: {(done.stderr or done.stdout).strip()[:300]}")


def remove_volume(engine: str, name: str) -> bool:
    """Remove the volume; False (never an error) when the engine refuses."""
    try:
        return _run(engine, ["volume", "rm", "-f", name], timeout=30).returncode == 0
    except CopyError:
        return False


def list_volumes(engine: str) -> list[str] | None:
    """The names of the labelled volumes; None when the engine cannot say."""
    try:
        done = _run(engine, ["volume", "ls", "--filter", f"label={LABEL}", "--format", "{{.Name}}"], timeout=30)
    except CopyError:
        return None
    return [line.strip() for line in done.stdout.splitlines()] if done.returncode == 0 else None


def sweep_stale(engine: str, is_alive: Callable[[int], bool] = pid_alive,
                kept: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Remove labelled volumes whose creating process is gone (a crashed session), but none of ``kept`` (unsaved work,
    with its ``-state`` volume). Returns the removed names."""
    removed: list[str] = []
    for name in list_volumes(engine) or []:
        match = _NAME.match(name)
        if (match and name.removesuffix("-state") not in kept and not is_alive(int(match.group(1)))
                and remove_volume(engine, name)):
            removed.append(name)
    return removed


def _fill_command(engine: str, image: str, volume: str) -> list[str]:
    return [engine, "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true", "--user", "1000:1000", "--entrypoint", "tar",
            "-v", f"{volume}:/workspace:rw", image, "-x", "-f", "-", "-C", "/workspace", "--no-same-owner"]


def fill_volume(engine: str, image: str, volume: str, write_tar: Callable[[Any], None], timeout: float) -> None:
    """Run ``tar -x`` in a throw-away container on ``volume`` and let ``write_tar(stream)`` write the archive to
    its stdin. Killed after ``timeout`` seconds. A failure raises :class:`CopyError`."""
    try:
        proc = subprocess.Popen(_fill_command(engine, image, volume), stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError as e:
        raise CopyError(f"cannot start the container engine: {e}") from None
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        _feed(proc, write_tar)
    finally:
        timer.cancel()
    if proc.returncode != 0:
        err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", errors="replace").strip()
        raise CopyError(f"copying the workspace into the volume failed (exit {proc.returncode}, limit {timeout:g}s): "
                        f"{err[:300]}")


def _feed(proc: subprocess.Popen, write_tar: Callable[[Any], None]) -> None:
    try:
        stream = proc.stdin
        if stream is None:
            raise CopyError("the container engine gave no input pipe")
        write_tar(stream)
        stream.close()
    except (BrokenPipeError, OSError):
        pass  # tar died or the timer killed it: the exit code below says so
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    proc.wait()
