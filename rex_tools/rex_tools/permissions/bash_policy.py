# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The four levels of the bash lists (security step 7g), strictest wins: 1 a denied word in the raw text -> ask;
2 a denied head after normalisation -> deny, every mode; 3 a head not on the allowed list, or breaking its argument rule
-> ask, also under skip ("sticky"); 4 else allow. An opaque form asks, and is denied under skip. An allowed head still
asks when it writes a file, sets a variable, takes a run-time value or names a path outside the workspace."""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from .cmd_lists import Lists
from .cmd_norm import Invocation, Normalised, normalise
from .hard_deny import deny_message, dialects
from .secret_paths import glob_secret, names_secret

SAFE_WRITES = frozenset(("/dev/null", "nul", "$null", "&1", "&2"))
_CHEAP = re.compile(r"[\'\"\\^`]")
_IFS = re.compile(r"\$\{ifs[^}]{0,8}\}|\$ifs\b")
_PERCENT = re.compile(r"%\w+%")
_DRIVE = re.compile(r"[A-Za-z]:")
_SWITCH = re.compile(r"/\w[^/\\]*$")  # a cmd.exe switch (/s, /c:x), not a path
_GREPS = ("grep", "egrep", "fgrep", "rg", "diff")  # heads that can walk a whole folder tree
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


def _outside(path: str, root: Path) -> bool:
    if _DRIVE.match(path) and os.name != "nt":
        return True
    try:
        return not (root / os.path.expanduser(path)).resolve().is_relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return True


def _arg_problem(arg: str, family: str, root: Path) -> str | None:
    """Why an argument of an allowed head still needs a question, or None."""
    if "$" in arg or "`" in arg or (family == "cmd" and _PERCENT.search(arg)):
        return "holds a value only known at run time"
    value = arg.partition("=")[2] if arg.startswith("-") and "=" in arg else arg
    if names_secret(arg) or (".." in arg and names_secret(posixpath.normpath(arg.replace("\\", "/")))) or \
            glob_secret(value, family == "posix"):
        return "names a file that may hold secrets"
    if family == "cmd" and _SWITCH.match(value):
        return None
    if ("/" in value or "\\" in value or value.startswith(("~", "..")) or _DRIVE.match(value)) and _outside(value, root):
        return "names a path outside the workspace"
    return None


def _side_effects(norm: Normalised, root: Path) -> str | None:
    bad = next((w for w in norm.writes if w.casefold() not in SAFE_WRITES), None)
    if bad:
        return f"writes the file {bad[:40]!r}"
    bad = next((r for r in norm.reads if r.casefold() not in SAFE_WRITES and _arg_problem(r, "posix", root)), None)
    if bad:
        return f"reads the file {bad[:40]!r} by redirection ({_arg_problem(bad, 'posix', root)})"
    if norm.assigns:
        return "sets an environment variable for a command"
    for call in norm.calls:
        for arg in call.args:
            why = _arg_problem(arg, call.family, root)
            if why:
                return f"'{call.head}' argument {arg[:40]!r} {why}"
        if call.head in _GREPS and _searches_all(call):
            return f"'{call.head}' searches the whole workspace, secret files included"
    return None


def _searches_all(call: Invocation) -> bool:
    """A recursive search over the workspace root (``grep -r x .``, ``grep -d recurse x``, ``rg x``, ``diff -Nr . b``)."""
    shorts = "".join(a[1:] for a in call.args if a.startswith("-") and not a.startswith("--"))
    longs = [a.partition("=")[0] for a in call.low if a.startswith("--")]
    if not (call.head == "rg" or "r" in shorts.casefold() or "recurse" in call.low
            or any(n.startswith(("--rec", "--dereference-r", "--dir")) for n in longs)):
        return False
    plain = [a for a in call.args if not a.startswith("-")]
    return len(plain) <= 1 or any(a in (".", "./", "..", "*") for a in plain)


def _unlisted(calls: list[Invocation], lists: Lists) -> list[Invocation]:
    return [c for c in calls if not lists.allows(c)]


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
    if _ESCAPE.search(command):
        return BashVerdict("ask", "holds a terminal escape sequence (it could rewrite the screen or clipboard)")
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
