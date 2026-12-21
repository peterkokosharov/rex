# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""What a command could reach, answered by the disk (security step 7q). Instead of guessing from the command text,
rex expands an unquoted glob and walks a recursive target against the real files, from the effective working folder,
and lets the command pass only when every file it could reach is harmless: inside the workspace (symlinks resolved),
not a secret name, no Windows 8.3 short name (``ENV~1``), and few enough (``CAP_ENTRIES`` / ``CAP_SECONDS``). Any
error, a cap hit or a doubt asks (``Ask``). Hidden files are included on purpose (more than bash would match)."""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

from .secret_paths import SECRET_DIRS, fold, secret_file

CAP_ENTRIES = 20_000
CAP_SECONDS = 2.0
ODD_BRACKET = re.compile(r"\[.*(?:\^|\[[:=.])")  # [^x], [[:alpha:]], [[=i=]]: bash and Python read them differently
SHORT_NAME = re.compile(r"~\d")  # a Windows 8.3 short name: ENV~1, GIT~1, ID_ED2~1 (checked on every OS)
_FOLDERS = frozenset((*SECRET_DIRS, ".git"))


class Ask(Exception):
    """The disk check cannot clear the command: the message says why."""


def name_problem(rel: str) -> str:
    """Why a path (relative to the workspace, ``/`` or ``\\``) is not harmless by its name, else ``""``."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    for part in parts:
        if SHORT_NAME.search(part):
            return f"{part!r} looks like a Windows short name (it could stand for a secret)"
        if fold(part).rstrip(". ") in _FOLDERS:
            return f"it is or lies in the secret folder {part!r}"
    return f"{parts[-1]!r} is a secret file" if parts and secret_file(rel) else ""


class Reach:
    """The check of one command: shared entry and time budget, the workspace ``root`` (already resolved)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.count = 0
        self.t0 = time.monotonic()

    def tick(self) -> None:
        self.count += 1
        if self.count > CAP_ENTRIES or time.monotonic() - self.t0 > CAP_SECONDS:
            raise Ask("it could reach too many files to check")

    def rel(self, path: str) -> str:
        """``path`` (absolute or relative to the working folder, links resolved) relative to the root; Ask when outside."""
        try:
            real = Path(os.path.realpath(path))
            inside = real.is_relative_to(self.root)
            rel = real.relative_to(self.root).as_posix() if inside else ""
        except (OSError, ValueError, RuntimeError) as exc:
            raise Ask(f"cannot check {path[:40]!r} ({type(exc).__name__})") from exc
        if not inside:
            raise Ask(f"{path[:40]!r} leads outside the workspace (a link or a path)")
        return rel

    def vet(self, path: str, walk: bool, hidden: bool = True) -> None:
        """One reached path: inside, harmless by name, and with ``walk`` the whole folder below it."""
        self.tick()
        why = name_problem(self.rel(path))
        if why:
            raise Ask(why)
        if walk and os.path.isdir(path):
            self._walk(path, hidden)

    def _walk(self, top: str, hidden: bool) -> None:
        seen: set[str] = set()
        stack = [top]
        while stack:
            here = stack.pop()
            real = os.path.realpath(here)
            if real in seen:
                continue
            seen.add(real)
            try:
                with os.scandir(here) as it:
                    entries = list(it)
            except OSError as exc:
                raise Ask(f"cannot list {here[:40]!r} ({type(exc).__name__})") from exc
            for entry in entries:
                self.tick()
                if hidden or not entry.name.startswith("."):
                    self._entry(entry, stack)

    def _entry(self, entry: os.DirEntry[str], stack: list[str]) -> None:
        try:
            is_link = entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()
            is_dir = entry.is_dir()
        except OSError as exc:
            raise Ask(f"cannot inspect {entry.name[:40]!r} ({type(exc).__name__})") from exc
        why = name_problem(entry.name)
        if why:
            raise Ask(why)
        if is_link:  # a link leaving the workspace asks, and so does one that leads to a secret
            why = name_problem(self.rel(entry.path))
            if why:
                raise Ask(why)
        if is_dir:
            stack.append(entry.path)

    def expand(self, pattern: str, cwd: Path, walk: bool, hidden: bool = True) -> None:
        """A glob as the shell would expand it (dotfiles included) from ``cwd``: every match is vetted."""
        if ODD_BRACKET.search(pattern):
            raise Ask("a bracket with ^ or a [:class:] cannot be matched like bash does")
        try:
            for hit in glob.iglob(pattern, root_dir=str(cwd), include_hidden=True):
                self.tick()
                path = os.path.join(cwd, hit)
                if walk or not os.path.isdir(path):  # a folder given to cat / head and the like is only an error
                    self.vet(path, walk, hidden)
                else:
                    self.tick()
        except (OSError, ValueError, re.error) as exc:
            raise Ask(f"cannot expand {pattern[:40]!r} ({type(exc).__name__})") from exc

    def worktree(self, cwd: Path) -> Iterator[tuple[str, str]]:
        """``(path relative to cwd, absolute path)`` of every entry below ``cwd``, links not followed, ``.git`` skipped."""
        stack = [str(cwd)]
        while stack:
            here = stack.pop()
            try:
                with os.scandir(here) as it:
                    entries = list(it)
            except OSError as exc:
                raise Ask(f"cannot list {here[:40]!r} ({type(exc).__name__})") from exc
            for entry in entries:
                self.tick()
                if entry.name == ".git":
                    continue
                yield os.path.relpath(entry.path, cwd).replace("\\", "/"), entry.path
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)

    def pathspec(self, pattern: str, cwd: Path) -> None:
        """A git pathspec glob (git expands it itself; ``*`` crosses ``/``): the entries it matches are vetted."""
        if ":" in pattern or ODD_BRACKET.search(pattern):
            raise Ask("a pathspec with magic, a ^ bracket or a [:class:] cannot be checked")
        want = pattern.replace("\\", "/").removeprefix("./")
        for rel, path in self.worktree(cwd):
            if fnmatch.fnmatchcase(rel, want):
                self.vet(path, True)
