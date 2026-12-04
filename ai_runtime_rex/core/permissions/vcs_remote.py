# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Which bash parts may reach a git remote or run unknown git code (SM design step 3), by ALLOW-LIST.

A bash part that runs git is safe only if its subcommand is in ``LOCAL_GIT_OPS`` (the git tool's read set plus
clearly local operations). Every other subcommand (push, fetch, pull, send-pack, subtree, remote update,
submodule, ls-remote, an alias like ``git p``, ``git config``) is an unknown / remote git action: ``vcs.push``
for push, ``vcs.sync`` for fetch / pull / remote add / set-url, ``vcs.other`` for the rest. All are denied by
default; the opt-in is an allow rule that NAMES the operation (``bash(git push*)``), never ``bash(*)``.
Parts come from ``deny_subjects`` (wrappers, ``git -C``, ``-c alias.x=push`` and ``/usr/bin/git`` normalised).
A part whose command word is not literal, or that runs a script file, is "opaque" and never allowed. Best
effort, like the rest of the bash scan; the container and the network are the real boundary.
"""

from __future__ import annotations

import re

from ..tools.git import READ_OPS
from .bash_parse import PREFIX_SCAN_CHARS, deny_subjects, dynamic_command_word, too_complex

PUSH = "vcs.push"
SYNC = "vcs.sync"
OTHER = "vcs.other"
LOCAL_GIT_OPS = frozenset(READ_OPS) | {"show", "show-ref", "add", "commit", "switch", "checkout", "restore", "stash",
                                       "rev-parse"}
_SYNC_OPS = {"fetch", "pull"}
_REMOTE_SYNC = {"add", "set-url"}
_REMOTE_LOCAL = {"-v", "--verbose", "show", "get-url"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "source", "."}
_GIT_WORD = re.compile(r"\bgit(?:\.exe)?\b", re.IGNORECASE)


def part_action(part: str) -> str | None:
    """``vcs.push`` / ``vcs.sync`` / ``vcs.other`` for a normalised bash part that runs git with a subcommand
    outside ``LOCAL_GIT_OPS``; None for anything else (including a git part that is local)."""
    words = part.split()
    if not words or words[0] != "git":
        return None
    op = words[1].lower() if len(words) > 1 else ""
    if op in LOCAL_GIT_OPS or not op:
        return None
    if op == "push":
        return PUSH
    if op in _SYNC_OPS:
        return SYNC
    if op == "remote":
        sub = words[2].lower() if len(words) > 2 else "-v"
        return None if sub in _REMOTE_LOCAL else (SYNC if sub in _REMOTE_SYNC else OTHER)
    return OTHER


def part_op(part: str) -> str:
    """The git subcommand of a part (``push``), for matching an allow rule that names it."""
    words = part.split()
    return words[1].lower() if len(words) > 1 else ""


def opaque_part(part: str) -> bool:
    """A part that runs a script file or a program path (``bash ./p.sh``, ``sh x``, ``./x.sh``, ``source x``)."""
    words = part.split()
    if not words:
        return False
    head = words[0].replace("\\", "/")
    if head in _SHELLS:
        return any(not w.startswith("-") for w in words[1:])
    return head.startswith(("./", "../")) or (head.endswith((".sh", ".bash")) and "/" in head)


def analyse(command: str) -> tuple[list[tuple[str, str]], bool]:
    """``([(action, part)...], opaque)``: the remote / unknown git parts of a bash command and whether some part
    has a non-literal command word or runs a script. A command too big to scan is read up to ``PREFIX_SCAN_CHARS``
    and, when it mentions git anywhere, counts as one ``vcs.other`` part (it cannot be fully analysed)."""
    big = too_complex(command)
    text = command[:PREFIX_SCAN_CHARS] if big else command
    parts, too_deep = deny_subjects(text)
    found = [(a, p) for p in parts if (a := part_action(p))]
    if big and _GIT_WORD.search(command) and not found:
        found = [(OTHER, "git ...")]
    opaque = dynamic_command_word(text, parts) or too_deep or any(opaque_part(p) for p in parts)
    return found, opaque


def remote_actions(command: str) -> list[str]:
    """The distinct remote / unknown actions in a bash command, ``vcs.push`` first."""
    found = {a for a, _ in analyse(command)[0]}
    return sorted(found, key=lambda a: (a != PUSH, a))
