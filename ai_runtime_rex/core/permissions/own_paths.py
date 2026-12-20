# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""rex's own files are protected from tool writes, like ``.git``: its config folder (config.yaml, .env), the
legacy config folder, the state folder, and every file or folder named in a ``hooks.pre_tool`` command.

An agent that could rewrite them could switch permissions off (for example ``permissions.sandbox_auto_bash`` plus a
hook that always answers allow) or replace the guard script. Denied in every mode, for fileops / edit writes and
for bash commands that name such a path AND write (a redirect, or a writing command word). Reading stays allowed.
The bash check is a heuristic on the command text; the real protection of a guard script is that it lies outside
the workspace and is not writable (see docs/HOOKS.md)."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any, Iterable

from . import git_paths

MESSAGE = ("Permission denied (rex's own config, .env, state folder and hook scripts are protected: a tool "
           "cannot write them, and a command that names one of them and also writes anywhere is refused too; change them by "
           "hand in your own shell on the host)")
_PATH_KEYS = ("path", "dest", "destination", "to", "target", "new_path")
_WRITE_WORDS = frozenset({
    "tee", "cp", "mv", "rm", "ln", "sed", "chmod", "chown", "truncate", "dd", "install", "touch", "mkdir", "rmdir",
    "rsync", "unlink", "shred", "ed", "vi", "vim", "nano", "awk", "perl", "ruby", "node", "python", "python3", "sh",
    "bash", "zsh", "git", "curl", "wget", "tar", "unzip", "zip", "7z", "xargs", "find", "eval", "source", "cat",
})
_SPLIT = re.compile(r"[;&|\n]+")


def own_roots(extra: Iterable[str] = ()) -> list[str]:
    """Absolute, real, case-folded paths of everything protected now (looked up on each call: env may change)."""
    from ..config import config as cfg_mod
    from ..config import paths
    raw: list[Path] = [paths.config_dir(), cfg_mod.DEFAULT_ENV_PATH, paths.state_home()]
    raw += [Path.home() / ".config" / name for name in paths.LEGACY_CONFIG_DIR_NAMES]
    raw += [Path(p) for p in extra if p]
    return sorted({_fold(os.path.realpath(p)) for p in raw} | {_fold(os.path.abspath(p)) for p in raw})


def _fold(path: str) -> str:
    return os.path.normcase(path).casefold()


def _inside(candidate: str, roots: list[str]) -> bool:
    low = _fold(candidate)
    return any(low == r or low.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _candidates(raw: str, cwd: str) -> list[str]:
    raw = os.path.expanduser(raw)
    joined = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
    return [os.path.normpath(joined), os.path.realpath(joined)]


def protected_own_path(tool: str, args: dict[str, Any], workspace: str, extra: Iterable[str] = ()) -> bool:
    """True when a fileops/edit WRITE call, or a bash command that writes, names one of rex's own files.
    The caller decides whether the call is a write (fileops reads never reach this)."""
    ws = os.path.realpath(workspace or ".")
    roots = own_roots(extra)
    if tool in ("fileops", "edit"):
        for key in _PATH_KEYS:
            raw = args.get(key)
            if isinstance(raw, str) and raw.strip() and any(_inside(c, roots) for c in _candidates(raw, ws)):
                return True
        return False
    if tool == "bash":
        return _bash_writes_own(str(args.get("command", "")), str(args.get("cwd") or ws), roots)
    return False


def _tokens(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return command.split()


def _bash_writes_own(command: str, cwd: str, roots: list[str]) -> bool:
    redirect = ">" in command
    for part in _SPLIT.split(command):
        words = _tokens(part)
        if not words:
            continue
        names = {os.path.basename(w).lower() for w in words[:1]} | {w.lower() for w in words if w in _WRITE_WORDS}
        writes = redirect and ">" in part or bool(names & _WRITE_WORDS - {"cat"})
        if not writes:
            continue
        for word in words:
            for piece in re.split(r"[<>=]+", word):
                if piece and (os.sep in piece or "/" in piece or piece.startswith("~")) \
                        and any(_inside(c, roots) for c in _candidates(piece, cwd)):
                    return True
    return False


def protected_message(tool: str, args: dict[str, Any], kind: str, guarded: bool, workspace: str,
                      extra: Iterable[str] = ()) -> str | None:
    """The refusal text when a call writes git control files or rex's own files, else None (one check for rules.py)."""
    if kind == "write" and git_paths.protected_git_path(tool, args, workspace, guarded):
        return git_paths.MESSAGE
    if (kind == "write" or tool == "bash") and protected_own_path(tool, args, workspace, extra):
        return MESSAGE
    return None
