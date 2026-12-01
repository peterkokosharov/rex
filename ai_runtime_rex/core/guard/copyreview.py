# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The review list of the guard copy mode (design 2026-12-01, section 3): files that a host action runs without
the user feeling that he runs them (git attributes and config includes, hook managers, build and environment
files, editor tasks). A changed file on this list is held until the user approves it, file by file.

Matching is case-insensitive and at any depth. The built-in list cannot be shrunk by configuration.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from .copyin import _git_run

_NAMES = frozenset({
    ".gitattributes", ".gitmodules", ".gitconfig", ".pre-commit-config.yaml", ".pre-commit-hooks.yaml",
    "package.json", "makefile", "gnumakefile", ".envrc", "mise.toml", ".mise.toml", ".tool-versions",
})
_GLOBS = ("lefthook*.yml", "lefthook*.yaml", ".lefthook*.yml", ".lefthook*.yaml", ".lintstagedrc*",
          "lint-staged.config.*", "*.mk")
_DIRS = frozenset({".lefthook", ".husky", ".vscode", ".idea", ".devcontainer"})


@dataclass(frozen=True)
class GitDriven:
    """Workspace paths (case-folded, POSIX) that the repository's own config makes git read or run."""

    files: frozenset[str] = frozenset()
    prefixes: tuple[str, ...] = ()


def builtin_reason(path: str) -> str | None:
    """Why ``path`` is on the built-in review list; None when it is not."""
    parts = path.casefold().split("/")
    name = parts[-1]
    hit = next((p for p in parts[:-1] if p in _DIRS), None)
    if hit:
        return f"{hit} folder: run by an editor or hook manager"
    if name in _NAMES or any(fnmatch.fnmatchcase(name, g) for g in _GLOBS):
        return f"{name}: read and run by git, a hook manager, make or the shell"
    return None


def review_reason(path: str, driven: GitDriven = GitDriven()) -> str | None:
    """The reason ``path`` is held for approval, or None."""
    folded = path.casefold()
    if folded in driven.files:
        return "named by include.path in the repository config"
    if any(folded.startswith(p) for p in driven.prefixes):
        return "inside the core.hooksPath folder"
    return builtin_reason(path)


def _inside_rel(workspace: Path, target: Path) -> str | None:
    try:
        return Path(os.path.realpath(target)).relative_to(os.path.realpath(workspace)).as_posix().casefold()
    except ValueError:
        return None


def git_driven(workspace: Path) -> GitDriven:
    """The include.path files and the hooksPath folder of the repository config that lie inside ``workspace``."""
    gitdir_raw = _git_run(workspace, ["rev-parse", "--absolute-git-dir"])
    if gitdir_raw is None:
        return GitDriven()
    gitdir = Path(gitdir_raw.decode("utf-8", errors="replace").strip())
    files: set[str] = set()
    out = _git_run(workspace, ["config", "--local", "-z", "--get-regexp", r"^(include|includeif\..*)\.path$"])
    for item in (out or b"").decode("utf-8", errors="replace").split("\0"):
        value = item.partition("\n")[2].strip()
        rel = _inside_rel(workspace, gitdir / os.path.expanduser(value)) if value else None
        if rel:
            files.add(rel)
    hooks = _git_run(workspace, ["config", "--local", "--get", "core.hooksPath"])
    prefixes: tuple[str, ...] = ()
    value = (hooks or b"").decode("utf-8", errors="replace").strip()
    rel = _inside_rel(workspace, workspace / os.path.expanduser(value)) if value else None
    if rel:
        prefixes = (rel + "/",)
    return GitDriven(frozenset(files), prefixes)
