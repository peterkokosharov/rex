# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""rex never runs as root / Administrator (step 7l). No flag, no environment variable, no config key.
It lives in rexlib so every front end, the web server included, can use it.

POSIX: effective or real uid 0. Windows: the process token is elevated (a UAC-filtered administrator is not
elevated and may run rex); if the question cannot be asked at all, the process counts as elevated (fail closed).
"""

from __future__ import annotations

import os
import sys
from typing import TextIO

EXIT_CODE = 5
MESSAGE = ('rex refuses to run as root/Administrator. Start it from a normal user account '
           '(no sudo, no "Run as administrator").')


def _windows_elevated() -> bool:
    try:
        import ctypes
        from ctypes import wintypes
        adv, k32 = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        token = wintypes.HANDLE()
        if adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            try:
                flag, size = wintypes.DWORD(), wintypes.DWORD()
                if adv.GetTokenInformation(token, 20, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(size)):
                    return bool(flag.value)  # TokenElevation
            finally:
                k32.CloseHandle(token)
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # ctypes missing or a call failed: unknown means elevated
        return True


def is_elevated() -> bool:
    """True when this process runs as root (POSIX) or with an elevated token (Windows)."""
    if os.name == "nt":
        return _windows_elevated()
    return any(getattr(os, name, lambda: 1)() == 0 for name in ("geteuid", "getuid"))


def refuse_if_elevated(stream: TextIO | None = None) -> None:
    """Print one clear line and exit with ``EXIT_CODE`` when elevated."""
    if is_elevated():
        (stream or sys.stderr).write(MESSAGE + "\n")
        sys.exit(EXIT_CODE)


def refuse_spawn() -> None:
    """A tool child is never started by an elevated process (library use of ``rex_tools``)."""
    if is_elevated():
        raise PermissionError(MESSAGE)
