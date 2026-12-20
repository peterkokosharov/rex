# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""One row of the tool catalog. Adding a tool = adding a ``ToolSpec`` (plus its sample, which the
generic per-row test replays against fakes)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_RE = r"(\d+(?:\.\d+)+)"

#: Categories (taxonomy section 1). ``os`` facts live in the machine row, not in tool rows.
CATEGORIES = frozenset({
    "runtime", "compiler", "binutils", "sdk", "pkgmgr", "build", "test", "debug", "dap", "lsp",
    "profile", "trace", "analysis", "sanitizer", "coverage", "ide", "vcs", "container", "db",
    "cloud", "shell", "docs", "vermgr", "agent",
})
TIERS = ("P0", "P1", "P2")
SYSTEMS = ("windows", "linux", "darwin")


@dataclass(frozen=True)
class RegRule:
    """A Windows registry key pattern (no hive; ``*`` = any subkey). ``value`` holds the install
    folder (or the exe itself when ``rel`` is ``""``); ``rel`` is the exe relative to the folder;
    ``rel=None`` = the value is a folder and that folder is the install (WSL distros).
    ``label`` names a value to store as the install's ``kind`` (a WSL distro name)."""

    key: str
    value: str
    rel: str | None = ""
    label: str | None = None


@dataclass(frozen=True)
class InfoRule:
    """Version or vendor from a file inside the install, no subprocess.

    ``rel`` is relative to the install home; ``mode`` ``text`` = regex on the file content,
    ``name`` = ``rel`` is a glob and the regex is applied to the matched file NAME (jar versions).
    Several ``rel`` alternatives are separated by ``|``.
    """

    rel: str
    regex: str
    field: str = "version"
    mode: str = "text"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str
    tier: str = "P0"
    exe: tuple[str, ...] = ()            # names looked up on PATH (default: the name)
    tags: tuple[str, ...] = ()
    version: tuple[str, ...] | None = ("--version",)  # None = never run, files and paths only
    regex: str = DEFAULT_RE
    stream: str = "both"                 # stdout | stderr | both
    timeout: float = 2.0
    cost: str = "c4"                     # cost class of the version command: c4 fast, c5 slow
    win: tuple[str, ...] = ()            # globs of the executable, {TOKENS} from the environment
    lin: tuple[str, ...] = ()
    mac: tuple[str, ...] = ()
    registry: tuple[RegRule, ...] = ()
    env_homes: tuple[tuple[str, str], ...] = ()   # (VAR, exe relative to the variable's folder)
    info: tuple[InfoRule, ...] = ()
    home_up: int = 2                     # exe -> home: how many folders up
    path_regex: str | None = None        # version taken from the install path (dir names)
    kinds: tuple[tuple[str, str], ...] = ()       # (sibling exe, kind) e.g. javac -> jdk
    default_kind: str | None = None
    siblings: tuple[str, ...] = ()       # sibling exes recorded as flags ``has-<name>``
    tools_dirs: tuple[str, ...] = ()     # extra folder-name globs searched in ~/tools (default: <name>*)
    tools_rel: tuple[str, ...] = ()      # exe paths relative to a matching ~/tools folder (server launchers)
    skip: tuple[str, ...] = ()           # regexes on the lower-case path: stubs, shims
    sample: str = ""                     # canned version output for the per-row test
    sample_version: str = ""
    live: tuple[str, ...] = ()           # systems where this row was verified on a real machine

    @property
    def names(self) -> tuple[str, ...]:
        return self.exe or (self.name,)

    def patterns(self, system: str) -> tuple[str, ...]:
        return {"windows": self.win, "linux": self.lin, "darwin": self.mac}.get(system, ())
