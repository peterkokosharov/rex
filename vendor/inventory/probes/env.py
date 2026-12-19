# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The probe environment: everything a probe touches is a field here, so tests inject fakes."""

from __future__ import annotations

import glob as _glob
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from .registry import read_registry
from .runner import RunResult, default_runner

TOKEN = re.compile(r"\{([^{}]+)\}")


def system_name() -> str:
    return {"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux")


def real_which_all(environ: Mapping[str, str], system: str) -> Callable[[str], list[str]]:
    """Every match of a name on PATH, in PATH order (``shutil.which`` returns only the first)."""

    def which_all(name: str) -> list[str]:
        out: list[str] = []
        for folder in filter(None, environ.get("PATH", "").split(os.pathsep)):
            hit = shutil.which(name, path=folder)
            if hit and hit not in out:
                out.append(hit)
        return out

    return which_all


def tcp_open(host: str, port: int, timeout: float = 0.3) -> bool:
    """Can a TCP connection to ``host:port`` be made? (loopback only by the callers; sends nothing)"""
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def fs_glob(pattern: str) -> list[str]:
    try:
        return sorted(_glob.glob(pattern))
    except OSError:
        return []


def fs_read(path: str, limit: int = 65536) -> str | None:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return None


@dataclass
class Env:
    system: str = field(default_factory=system_name)
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    which_all: Callable[[str], list[str]] | None = None
    runner: Callable[[list[str], float], RunResult] = default_runner
    registry: Callable[[str], list[dict[str, str]]] = read_registry
    glob: Callable[[str], list[str]] = fs_glob
    is_file: Callable[[str], bool] = os.path.isfile
    is_dir: Callable[[str], bool] = os.path.isdir
    read_text: Callable[[str], str | None] = fs_read
    home: str | None = None
    tcp_open: Callable[[str, int, float], bool] | None = None

    def __post_init__(self) -> None:
        if self.which_all is None:
            self.which_all = real_which_all(self.environ, self.system)
        if self.tcp_open is None:
            self.tcp_open = tcp_open
        if self.home is None:
            self.home = (self.environ.get("HOME") or self.environ.get("USERPROFILE")
                         or str(Path.home()))

    def expand(self, pattern: str) -> str | None:
        """Replace ``{VAR}`` tokens by (glob-escaped) values; None when a variable is unset."""
        missing = False

        def sub(match: re.Match) -> str:
            nonlocal missing
            name = match.group(1)
            value = self.home if name == "HOME" else self.environ.get(name)
            if not value:
                missing = True
                return ""
            return _glob.escape(value.replace("\\", "/"))

        out = TOKEN.sub(sub, pattern)
        return None if missing else out
