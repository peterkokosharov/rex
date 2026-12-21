# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The four levels of the bash lists (security step 7g), strictest wins: 1 a denied word in the raw text -> ask;
2 a denied head after normalisation -> deny, every mode; 3 a head not on the allowed list, or breaking its argument rule
-> ask, also under skip ("sticky"); 4 else allow. An opaque form asks, and is denied under skip. An allowed head still
asks when it writes a file, sets a variable, takes a run-time value, names a path outside the workspace, or has an argument
shape that could reach a secret (globs, braces, recursive reads, ``cd``): 7q judges those by the real files (``bash_disk.py``,
``bash_shape.py``)."""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from .bash_disk import SHORT_NAME, Ask, Reach
from .bash_shape import MAX_CWDS, cd_target, shape_problem
from .cmd_lists import Lists
from .cmd_norm import Invocation, Normalised, normalise
from .hard_deny import deny_message, dialects
from .secret_paths import glob_secret, names_secret
from .shell_globs import glob_problem

SAFE_WRITES = frozenset(("/dev/null", "nul", "$null", "&1", "&2"))
_CHEAP = re.compile(r"[\'\"\\^`]")
_IFS = re.compile(r"\$\{ifs[^}]{0,8}\}|\$ifs\b")
_GLOB_CHARS = re.compile(r"[*?\[]")
_PERCENT = re.compile(r"%\w+%")
_DRIVE = re.compile(r"[A-Za-z]:")
_DRIVE_REL = re.compile(r"[A-Za-z]:(?![\\/])")  # C:x, relative to the current folder of drive C
_SWITCH = re.compile(r"/\w[^/\\]*$")  # a cmd.exe switch (/s, /c:x), not a path
# A terminal escape in the arguments of an allowed command (printf / echo): ESC written as \e \E \033 \x1b \u001b
# \U0000001b \c[ or a raw 0x1b byte, or an OSC 52 clipboard write. It can clear or hijack the user's terminal.
_ESCAPE = re.compile(r"\x1b|\\(?:e(?![a-z0-9_.])|0{0,3}33(?![0-7])|x0*1b|u0*1b|U0*1b|c\[)|\]52;", re.IGNORECASE)
_SOFT_OPAQUE = ("variable command word",)  # PowerShell: `$x` at the start of a statement is an expression, not a call


@dataclass(frozen=True)
class BashVerdict:
    """``decision`` deny / ask / allow; ``head``: the one unlisted head "always" may add; ``opaque``: not followable."""

    decision: str
    reason: str = ""
    head: str = ""
    opaque: bool = False
    strict: bool = False  # asks, but is refused while permissions are skipped (an opted-in ``sudo``)


def cheap_unquote(text: str) -> str:
    """Case-folded text without quotes, escapes, carets, backticks; ``${IFS}`` / ``$IFS`` become a space."""
    return _CHEAP.sub("", _IFS.sub(" ", text.casefold()))


def _outside(path: str, root: Path, cwd: Path | None = None) -> bool:
    if _DRIVE.match(path) and os.name != "nt":
        return True
    try:
        return not ((cwd or root) / os.path.expanduser(path)).resolve().is_relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return True


def _linked_secret(path: str, root: Path, cwd: Path) -> bool:
    """Does ``path``, links resolved, name a secret (``docs/g/config`` where ``g`` is a link to ``.git``)?"""
    try:
        real = Path(os.path.realpath((cwd / os.path.expanduser(path))))
        return real.is_relative_to(root) and names_secret(real.relative_to(root).as_posix())
    except (OSError, ValueError, RuntimeError):
        return True


def _exists(value: str, cwd: Path) -> bool:
    """A bare name that is a file or a link here (a link may lead out of the workspace)."""
    try:
        return bool(value) and not value.startswith("-") and os.path.lexists(cwd / value)
    except (OSError, ValueError):
        return False


def _secret_in(arg: str, root: Path, cwd: Path) -> bool:
    """Does ``arg`` name a secret, as written and as joined with the working folder ``cwd`` (after ``cd``)?"""
    texts = [arg]
    if cwd != root and not os.path.isabs(arg) and not _DRIVE.match(arg):
        texts.append(posixpath.join(cwd.relative_to(root).as_posix(), arg.replace("\\", "/")))
    return any(names_secret(t) or (".." in t and names_secret(posixpath.normpath(t.replace("\\", "/")))) for t in texts)


def _arg_problem(arg: str, family: str, root: Path, cwd: Path | None = None) -> str | None:
    """Why an argument of an allowed head still needs a question, or None. ``cwd``: the working folder (after ``cd``)."""
    cwd = cwd or root
    if "$" in arg or "`" in arg or (family == "cmd" and _PERCENT.search(arg)):
        return "holds a value only known at run time"
    value = arg.partition("=")[2] if arg.startswith("-") and "=" in arg else arg
    if value.startswith("~") and value != "~" and not value.startswith("~/"):
        return "has a ~ form (~+ ~- ~user ~1) that rex cannot follow"
    if _secret_in(arg, root, cwd) or glob_secret(value, family == "posix"):
        return "names a file that may hold secrets"
    if family == "cmd" and _SWITCH.match(value):
        return None
    if _DRIVE_REL.match(value):
        return "is a drive-relative path (C:x) that rex cannot follow"
    pathlike = "/" in value or "\\" in value or value.startswith(("~", "..")) or _DRIVE.match(value)
    if pathlike or _exists(value, cwd):
        if _outside(value, root, cwd):
            return "names a path outside the workspace (or a link that leads out)"
        if _linked_secret(value, root, cwd):
            return "leads to a file that may hold secrets (through a link)"
    return None


def _call_problem(call: Invocation, root: Path, cwds: list[Path], reach: Reach) -> str | None:
    """The first problem of one call, judged from every candidate working folder (the root and each ``cd`` result)."""
    for cwd in tuple(cwds):
        for arg in call.args:
            why = _arg_problem(arg, call.family, root, cwd)
            if why:
                return f"'{call.head}' argument {arg[:40]!r} {why}"
        if call.head != "cd":
            why = shape_problem(call, root, cwd, reach)
        else:
            why, new = cd_target(call, root, cwd, _outside)
            if new is not None and new not in cwds:
                cwds.append(new)
        if why:
            return why
    return "the command changes folders too often to be followed" if len(cwds) > MAX_CWDS else None


def _redirect_problem(path: str, root: Path, cwd: Path, reach: Reach) -> str | None:
    """Why reading ``path`` by ``<`` / ``<>`` asks, from the working folder ``cwd`` (a glob is expanded there)."""
    why = _arg_problem(path, "posix", root, cwd)
    if why or not _GLOB_CHARS.search(path):
        return why or ("looks like a Windows short name" if SHORT_NAME.search(path) else None)
    try:
        reach.expand(path, cwd, False)
    except Ask as exc:
        return str(exc)
    return None


def _read_problem(norm: Normalised, root: Path, cwds: list[Path], reach: Reach) -> str | None:
    for read in (r for r in norm.reads if r.casefold() not in SAFE_WRITES):
        for cwd in cwds:
            why = _redirect_problem(read, root, cwd, reach)
            if why:
                return f"reads the file {read[:40]!r} by redirection ({why})"
    return None


def _side_effects(norm: Normalised, root: Path) -> str | None:
    bad = next((w for w in norm.writes if w.casefold() not in SAFE_WRITES), None)
    if bad:
        return f"writes the file {bad[:40]!r}"
    if norm.assigns:
        return "sets an environment variable for a command"
    cwds, reach = [root], Reach(root)
    for call in norm.calls:
        why = _call_problem(call, root, cwds, reach)
        if why:
            return why
    return _read_problem(norm, root, cwds, reach)


def _unlisted(calls: list[Invocation], lists: Lists) -> list[Invocation]:
    return [c for c in calls if not lists.allows(c)]


def _text_problem(command: str, shell: str | None) -> str | None:
    """Why the raw text asks: a terminal escape sequence, or an unquoted glob form rex cannot follow (step 7s)."""
    if _ESCAPE.search(command):
        return "holds a terminal escape sequence (it could rewrite the screen or clipboard)"
    glob = glob_problem(command, shell)
    return f"{glob}; it asks" if glob else None


def bash_verdict(command: str, shell: str | None, lists: Lists, workspace: str) -> BashVerdict:
    """The verdict of the lists for a bash command (levels 1-4 plus the opaque rule). Errors propagate (fail closed)."""
    norm = normalise(command, dialects(shell), lists.known)
    hard = deny_message(norm, lists)
    if hard or lists.broken:
        return BashVerdict("deny", hard or f"Permission denied ({lists.broken})")
    elevated = next((c.head for c in norm.calls if c.head in lists.optin and lists.deny_hit(c)), "")
    if elevated:
        return BashVerdict("ask", f"'{elevated}' runs with other rights (opted in with `opt-in {elevated}`)", strict=True)
    if norm.opaque or any(re.search(r"[%$`]", c.head) for c in norm.calls):
        soft = shell == "powershell" and all(r in _SOFT_OPAQUE for r in norm.opaque)  # asks, but skip does not deny it
        why = norm.opaque[0] if norm.opaque else "command word built at run time"
        return BashVerdict("ask", f"cannot be checked ({why}); rewrite it as plain commands", opaque=not soft)
    text = _text_problem(command, shell)
    if text:
        return BashVerdict("ask", text)
    word = lists.sweep.search(cheap_unquote(command)) if lists.sweep else None
    if word:
        return BashVerdict("ask", f"mentions the denied command '{word.group(1)}' (bash-deny.txt)")
    unlisted = _unlisted(norm.calls, lists)
    if not norm.calls and command.strip() and not command.lstrip().startswith("#"):
        return BashVerdict("ask", "cannot be parsed into commands")
    if unlisted:
        first = unlisted[0]
        one = len({c.head for c in unlisted}) == 1 and first.head not in lists.allow
        note = " (the allowed list could not be read)" if lists.degraded else ""
        why = f"'{first.head}' is not on rex's allowed command list{note}" if first.head not in lists.allow \
            else f"'{first.raw[:60]}' uses an option or subcommand that is not on rex's allowed command list"
        return BashVerdict("ask", why, first.head if one and not _side_effects(norm, Path(workspace).resolve()) else "")
    problem = _side_effects(norm, Path(workspace).resolve())
    return BashVerdict("ask", f"{problem}; it asks even though the command is on the allowed list") if problem \
        else BashVerdict("allow")
