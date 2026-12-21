# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Argument shapes that ask although the head is on the allowed list (security step 7p). The owner's model: allowed =
harmless, else ask. rex never expands a glob against the disk; it asks.

* An unquoted glob or brace group (``cat *``, ``head k*``, ``cat src/{.e,}nv``) asks: the shell would decide which
  files the command reads. A quoted one is the command's own pattern (``grep 'a*b' f``, ``find -name '*.py'``) and
  passes. ``ls`` ``echo`` and the like print names only and are exempt. Git reads pathspecs itself: a quoted glob asks.
* A recursive read asks: ``rg`` (always recursive) and ``diff`` with a folder argument or no path at all, any
  ``grep -r``, ``git diff --no-index`` (and ``git diff A B`` outside a repository, which means the same). ``rg x
  file.py`` and ``diff a b`` over files stay allowed.
* ``cd`` is allowed with exactly one literal path inside the workspace; every other ``cd`` (no path, ``-``, ``~``,
  an option, a value only known at run time) asks, because later relative paths would count from a folder rex did
  not check. Any ``cd`` in the chain makes the recursive heads above ask.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from .cmd_norm import _MAGIC, Invocation

NAMES_ONLY = frozenset(("ls", "dir", "vdir", "echo", "printf", "du", "df"))  # print names / sizes, never contents
_GREPS = frozenset(("grep", "egrep", "fgrep"))
_RG_QUIET = ("--files", "--type-list", "--version", "--help")  # rg modes that print names or text, not file contents
_RG_VALUE_SHORT = "egtTABCmj"  # the short options of rg's allowed-option list that take a value
_RG_VALUE_LONG = frozenset(("--regexp", "--glob", "--iglob", "--type", "--type-not", "--max-count", "--max-depth",
                            "--context", "--after-context", "--before-context", "--color", "--colors", "--sort",
                            "--sortr"))
_GREP_RECURSIVE = ("--recursive", "--dereference-recursive")


def _magic(call: Invocation) -> bool:
    if call.family == "posix" and len(call.bare) == len(call.args):
        return any(call.bare)
    return any(_MAGIC.search(a) or a.startswith("{") for a in call.args)


def _git_pathspec(call: Invocation) -> bool:
    """A glob inside a git argument that is a pathspec or a revision (git expands it itself, quoted or not)."""
    args = list(call.args)
    sub = next((a for a in args if not a.startswith("-")), "")
    if sub in ("ls-files", "ls-tree"):  # they print names only
        return False
    if sub == "grep":  # the first plain word after it is the pattern, the value of -e is one too
        at = args.index(sub)
        rest = args[at + 1:]
        drop = {i + 1 for i, a in enumerate(rest) if a == "-e"}
        plain = [a for i, a in enumerate(rest) if i not in drop and not a.startswith("-")]
        skip = 0 if "-e" in rest else 1
        return any(_MAGIC.search(a) for a in plain[skip:])
    return any(_MAGIC.search(a) for a in args if not a.startswith("-"))


def dirish(arg: str, root: Path) -> bool:
    """A folder (or the current folder, or something we cannot tell): ``''``, ``src``, ``./.``, ``src/..``, ``src/``."""
    if arg == "-":
        return False
    if arg == "" or arg.endswith(("/", "\\")):
        return True
    try:
        return (root / os.path.expanduser(arg)).is_dir()
    except (OSError, ValueError):
        return True


def _rg_short(bundle: str) -> tuple[bool, bool]:
    """(the bundle takes the next argument as a value, it names the pattern by -e / -f): ``-C3`` no, ``-C`` yes, ``-ie`` both."""
    for k, ch in enumerate(bundle[1:], 1):
        if ch in _RG_VALUE_SHORT or ch == "f":
            return k == len(bundle) - 1, ch in "ef"
    return False, False


def _rg_paths(args: tuple[str, ...]) -> list[str]:
    """The path arguments of an ``rg`` call: no options, no option values, no pattern (a missing path is the folder)."""
    paths: list[str] = []
    patterned, rest, i = False, False, 0
    while i < len(args):
        a, i = args[i], i + 1
        if rest or not a.startswith("-") or a == "-":
            paths.append(a)
        elif a == "--":
            rest = True
        elif a.startswith("--"):
            name, eq, _ = a.partition("=")
            patterned = patterned or name in ("--regexp", "--file")
            i += 1 if name in _RG_VALUE_LONG and not eq else 0
        else:
            takes, pattern = _rg_short(a)
            patterned = patterned or pattern
            i += 1 if takes else 0
    return paths if patterned else paths[1:]


def _grep_recursive(call: Invocation) -> bool:
    shorts = "".join(a[1:] for a in call.args if a.startswith("-") and not a.startswith("--"))
    longs = [a.partition("=")[0] for a in call.low if a.startswith("--") and len(a) > 3]
    return "r" in shorts.casefold() or any("recurse" in a for a in call.low if a.startswith("-")) or "recurse" in call.low \
        or any(n in ("--recursive", "--dereference-recursive") or
               any(r.startswith(n) for r in _GREP_RECURSIVE) for n in longs)


def _recursion(call: Invocation, root: Path, has_cd: bool) -> str | None:
    """Why a recursive reader (or ``diff`` over folders) asks, or None."""
    head = call.head
    if head in _GREPS and _grep_recursive(call):
        return f"'{head}' searches folders recursively, secret files included"
    if head == "rg" and not any(a in _RG_QUIET for a in call.args):
        paths = _rg_paths(call.args)
        if not paths:
            return "'rg' searches the whole workspace, secret files included"
        if has_cd or any(dirish(p, root) for p in paths):
            return "'rg' searches a folder (or a folder after cd), secret files included"
    if head == "diff" and (has_cd or any(dirish(a, root) for a in call.args if a == "" or not a.startswith("-"))):
        return "'diff' reads a folder, secret files included"
    return None


def _in_repo(root: Path) -> bool:
    return any((p / ".git").exists() for p in (root, *root.parents))


def _git_problem(call: Invocation, root: Path) -> str | None:
    plain = [a for a in call.args if not a.startswith("-")]
    if "--no-index" in call.low or (plain[:1] == ["diff"] and len(plain) > 2 and not _in_repo(root)):
        return "'git diff' compares files outside the index (--no-index), folders and secret files included"
    return "'git' reads files by a pathspec glob, secret files included" if _git_pathspec(call) else None


def cd_problem(call: Invocation, root: Path, outside: Callable[[str, Path], bool]) -> str | None:
    """None only for ``cd`` with exactly one literal path inside the workspace."""
    arg = call.args[0] if len(call.args) == 1 else ""
    if not arg or arg.startswith(("-", "~")) or any(c in arg for c in "$`%") or _magic(call) or outside(arg, root):
        return "'cd' must have exactly one literal path inside the workspace (later paths count from there)"
    return None


def shape_problem(call: Invocation, root: Path, has_cd: bool, outside: Callable[[str, Path], bool]) -> str | None:
    """Why ``call`` (an allowed head) asks for its argument shape, or None. ``outside(path, root)`` is the path test."""
    if call.head == "cd":
        return cd_problem(call, root, outside)
    if call.head not in NAMES_ONLY and call.head != "git" and _magic(call):
        return f"'{call.head}' has a glob or brace argument that the shell would expand to files rex cannot see"
    if call.head == "git":
        return _git_problem(call, root) or ("git has a glob or brace argument" if _magic(call) else None)
    return _recursion(call, root, has_cd)
