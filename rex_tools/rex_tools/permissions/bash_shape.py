# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Argument shapes that need the disk to be judged although the head is on the allowed list (security steps 7p, 7q).
The owner's model: allowed = harmless, else ask. 7q: rex no longer guesses from the command text where the disk can
answer (``bash_disk.py``): it expands an unquoted glob and walks a recursive target against the real files, from the
effective working folder, and asks only when something it could reach is a secret, outside the workspace, a Windows
short name, or too many.

* An unquoted glob (``cat *.py``) is expanded here like the shell does (dotfiles included); a brace group
  (``cat {a,b}``) always asks. A quoted glob is the command's own pattern (``grep 'a*b' f``). ``ls`` ``echo`` and the
  like print names only and are exempt. Git expands a pathspec glob itself: the worktree is matched, a ``:`` magic asks.
* A recursive read walks its targets: ``rg`` (a folder or none; hidden files are skipped by rg itself unless ``-g``),
  ``grep -r`` / ``-R`` / ``-d`` with anything but ``read`` / ``skip`` (also abbreviated), ``diff`` over folders.
  ``git diff --no-index`` and ``git diff A B`` outside a repository still ask.
* ``cd`` is allowed with exactly one literal path inside the workspace that is no secret folder; the working folder
  is tracked through the chain and joined with every later relative path (the root stays a candidate, a ``cd`` may
  sit in a subshell or a pipe).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from .bash_disk import SHORT_NAME, Ask, Reach, name_problem
from .cmd_norm import _MAGIC, Invocation

NAMES_ONLY = frozenset(("ls", "dir", "vdir", "echo", "printf", "du", "df"))  # print names / sizes, never contents
MAX_CWDS = 8
_GREPS = frozenset(("grep", "egrep", "fgrep"))
_RG_QUIET = ("--files", "--type-list", "--version", "--help")  # rg modes that print names or text, not file contents
_RG_VALUE_SHORT = "egtTABCmj"  # the short options of rg's allowed-option list that take a value
_RG_VALUE_LONG = frozenset(("--regexp", "--glob", "--iglob", "--type", "--type-not", "--max-count", "--max-depth",
                            "--context", "--after-context", "--before-context", "--color", "--colors", "--sort",
                            "--sortr"))
_GREP_VALUE_SHORT = "efmABCdD"  # grep's short options that take a value (the rest of the bundle, or the next argument)
_GREP_VALUE_LONG = ("--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context",
                    "--directories", "--devices", "--include", "--exclude", "--exclude-from", "--exclude-dir", "--label",
                    "--binary-files")
_GLOB = re.compile(r"[*?\[]")
_RANGE_TRACE = re.compile(r"[^/\\.]\.\.[^/\\.]")  # what a glued {a..c} leaves behind: the normaliser drops the braces


def _bare(call: Invocation, i: int) -> bool:
    """Is argument ``i`` an unquoted glob or brace group (POSIX), or any glob-looking word (cmd, PowerShell)?"""
    if call.family == "posix" and len(call.bare) == len(call.args):
        return call.bare[i]
    return bool(_MAGIC.search(call.args[i])) or call.args[i].startswith("{")


def _brace(arg: str) -> bool:
    """A bare word that is (or may be) a brace group: no glob character, or the comma / range its braces left behind."""
    return not _GLOB.search(arg) or "," in arg or bool(_RANGE_TRACE.search(arg))


def _magic(call: Invocation) -> bool:
    return any(_bare(call, i) for i in range(len(call.args)))


def _git_magic(call: Invocation) -> list[tuple[int, str]]:
    """The glob arguments of a git call that are pathspecs or revisions (git expands them itself, quoted or not)."""
    args = list(call.args)
    sub = next((a for a in args if not a.startswith("-")), "")
    if sub in ("ls-files", "ls-tree"):  # they print names only
        return []
    skip: set[int] = set()
    if sub == "grep":  # the first plain word after it is the pattern, the value of -e is one too
        at = args.index(sub)
        plain = [i for i in range(at + 1, len(args)) if not args[i].startswith("-")]
        skip = {i + 1 for i in range(at + 1, len(args)) if args[i] == "-e"} | set(plain[:1] if "-e" not in args else ())
    return [(i, a) for i, a in enumerate(args) if i not in skip and not a.startswith("-") and _MAGIC.search(a)]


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


def _rg_hidden(args: tuple[str, ...]) -> bool:
    """rg skips hidden files unless a glob option may whitelist them (``--hidden`` / ``-u`` are not on the allowed list)."""
    return any(a.startswith(("--glob", "--iglob")) or (a.startswith("-") and not a.startswith("--") and "g" in a[1:])
               for a in args)


def _grep_long(name: str, value: str | None, nxt: str) -> tuple[bool, bool, bool]:
    """(recursive, names the pattern, takes the next argument) of a long grep option, abbreviations included."""
    if len(name) < 3:
        return False, False, False
    wants = any(v.startswith(name) for v in _GREP_VALUE_LONG)
    taken = value if value is not None else (nxt if wants else "")
    recursive = any(r.startswith(name) for r in ("--recursive", "--dereference-recursive")) or \
        ("--directories".startswith(name) and taken.casefold() not in ("read", "skip"))
    return recursive, "--regexp".startswith(name) or "--file".startswith(name), wants and value is None


def _grep_short(bundle: str, nxt: str) -> tuple[bool, bool, bool]:
    """(recursive, names the pattern, takes the next argument) of a short grep bundle (``-rn``, ``-A2``, ``-d rec``)."""
    recursive = False
    for k, ch in enumerate(bundle[1:], 1):
        recursive = recursive or ch in "rR"
        if ch in _GREP_VALUE_SHORT:
            rest = bundle[k + 1:]
            return recursive or (ch == "d" and (rest or nxt).casefold() not in ("read", "skip")), ch in "ef", not rest
    return recursive, False, False


def _grep_scan(args: tuple[str, ...]) -> tuple[list[str], bool, bool]:
    """(the non-option words, searches recursively, the pattern is given by -e / -f) of a grep call. A mistake errs
    toward more recursion and more paths."""
    words: list[str] = []
    recursive = patterned = rest = False
    i = 0
    while i < len(args):
        a, i = args[i], i + 1
        nxt = args[i] if i < len(args) else ""
        if rest or not a.startswith("-") or a == "-":
            words.append(a)
            continue
        rest = a == "--"
        name, eq, value = a.partition("=")
        rec, pat, takes = (False, False, False) if rest else \
            _grep_long(name, value if eq else None, nxt) if a.startswith("--") else _grep_short(a, nxt)
        recursive, patterned, i = recursive or rec, patterned or pat, i + (1 if takes else 0)
    return words, recursive, patterned


def _targets(call: Invocation) -> tuple[list[str], bool] | None:
    """``(paths, hidden files included)`` of a head that reads folders, else None. No path = the working folder."""
    head = call.head
    if head in _GREPS:
        words, recursive, patterned = _grep_scan(call.args)
        return (words + ([] if len(words) > (0 if patterned else 1) else ["."]), True) if recursive else None
    if head == "rg" and not any(a in _RG_QUIET for a in call.args):
        return _rg_paths(call.args) or ["."], _rg_hidden(call.args)
    if head == "diff":
        values = [a.partition("=")[2] for a in call.args if a.startswith("--") and "=" in a]
        return [a for a in call.args if a == "" or not a.startswith("-")] + values, True
    return None


def _in_repo(root: Path) -> bool:
    return any((p / ".git").exists() for p in (root, *root.parents))


def _short_problem(call: Invocation) -> str | None:
    """A Windows 8.3 short name in a path argument (``ENV~1`` stands for ``.env``). Git revisions (``HEAD~1``) are not
    paths: git is checked only in arguments with a slash and after ``--``."""
    after = False
    for a in call.args:
        after = after or a == "--"
        if a.startswith("-") and "=" not in a:
            continue
        value = a.partition("=")[2] if a.startswith("-") else a
        if call.head == "git" and not after and "/" not in value and "\\" not in value:
            continue
        if SHORT_NAME.search(value.rpartition(":")[2] if call.head == "git" else value):
            return f"'{call.head}' argument {a[:40]!r} looks like a Windows short name (it could stand for a secret)"
    return None


def _git_problem(call: Invocation, root: Path, cwd: Path, reach: Reach) -> str | None:
    plain = [a for a in call.args if not a.startswith("-")]
    if "--no-index" in call.low or (plain[:1] == ["diff"] and len(plain) > 2 and not _in_repo(root)):
        return "'git diff' compares files outside the index (--no-index), folders and secret files included"
    specs = dict(_git_magic(call))
    for i, arg in enumerate(call.args):
        if _bare(call, i):  # the shell expands it: git gets the names
            if _brace(arg):
                return "'git' has a brace argument that the shell would expand to files rex cannot see"
            reach.expand(arg, cwd, False)
        elif i in specs:  # git expands a quoted pathspec glob itself
            reach.pathspec(arg, cwd)
    return None


def _read_problem(call: Invocation, cwd: Path, reach: Reach) -> None:
    """Expand the unquoted globs and walk the recursive targets of an allowed reader; ``Ask`` when something is not clean."""
    target = _targets(call)
    hidden = target[1] if target else True
    for i, arg in enumerate(call.args):
        if _bare(call, i):
            if call.family != "posix" or _brace(arg) or arg.startswith("{"):
                raise Ask("has a glob or brace argument that the shell would expand to files rex cannot see")
            reach.expand(arg, cwd, target is not None, hidden)
    for path in (target[0] if target else ()):
        full = os.path.join(cwd, path)
        if not path.startswith("-") and os.path.lexists(full):
            reach.vet(full, True, hidden)


def cd_target(call: Invocation, root: Path, cwd: Path,
              outside: Callable[[str, Path, Path], bool]) -> tuple[str | None, Path | None]:
    """``(None, the new working folder)`` only for ``cd`` with exactly one literal path inside the workspace that is no
    secret folder (links resolved); else ``(why it asks, None)``."""
    arg = call.args[0] if len(call.args) == 1 else ""
    if not arg or arg.startswith(("-", "~")) or any(c in arg for c in "$`%") or _magic(call) or outside(arg, root, cwd) \
            or SHORT_NAME.search(arg):
        return "'cd' must have exactly one literal path inside the workspace (later paths count from there)", None
    new = Path(os.path.realpath(cwd / arg))
    why = name_problem(new.relative_to(root).as_posix()) if new.is_relative_to(root) else "it leaves the workspace"
    return (f"'cd' into a folder that is not harmless ({why})", None) if why else (None, new)


def shape_problem(call: Invocation, root: Path, cwd: Path, reach: Reach) -> str | None:
    """Why ``call`` (an allowed head other than ``cd``) asks for its argument shape, judged by the files under ``cwd``."""
    if call.head in NAMES_ONLY:
        return None
    why = _short_problem(call)
    if why:
        return why
    try:
        if call.head == "git":
            return _git_problem(call, root, cwd, reach)
        _read_problem(call, cwd, reach)
    except Ask as exc:
        return f"'{call.head}' {exc}"
    return None
