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

from ..git import READ_OPS
from .bash_parse import PREFIX_SCAN_CHARS, deny_subjects, dynamic_command_word, too_complex

PUSH = "vcs.push"
SYNC = "vcs.sync"
OTHER = "vcs.other"
LOCAL_GIT_OPS = frozenset(READ_OPS) | {"show", "show-ref", "add", "commit", "switch", "checkout", "restore", "stash",
                                       "rev-parse", "ls-files", "ls-tree", "blame", "describe", "shortlog", "grep",
                                       "cat-file", "merge-base", "rev-list", "whatchanged", "version", "init"}
_SYNC_OPS = {"fetch", "pull"}
_REMOTE_SYNC = {"add", "set-url"}
_REMOTE_LOCAL = {"-v", "--verbose", "show", "get-url"}
_GIT_WORD = re.compile(r"\bgit(?:\.exe)?\b", re.IGNORECASE)
_INTERPRETERS = re.compile(r"(?:sh|bash|zsh|dash|ksh|python[\d.]*|perl|node|ruby|php|pwsh|powershell)(?:\.exe)?")
# Environment names that may be set for a git command: author / committer identity and prompt switches. Any other
# GIT_* name (GIT_EDITOR, GIT_PAGER, GIT_SSH_COMMAND, GIT_CONFIG_*, GIT_EXEC_PATH ...) and the programs git starts
# through the environment (PAGER, EDITOR, VISUAL, *ASKPASS, LD_*) are denied, like the ``-c`` twins.
_ENV_OK = frozenset({"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                     "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE", "GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS"})
_NAME = r"(?:(?:GIT|LD|DYLD)_\w+|PAGER|EDITOR|VISUAL|HOME|XDG_CONFIG_HOME|\w*ASKPASS|\w*_PAGER|\w*_EDITOR)"
# A denied name SET on a command line with a git part: ``NAME=x`` (also ``export`` / ``env`` / ``declare -x``) or a
# builtin that sets it by name (``export NAME``, ``read NAME``, ``printf -v NAME``). Mentioning it in text
# (``git commit -m "fix PAGER bug"``) or reading it (``$HOME``) is not setting it.
_ENV_MENTION = re.compile(r"(?<![\w./$-])(" + _NAME + r")=|(?<![\w-])(?:export|declare|typeset|local|readonly|read|printf\s+-v)\s+(?:-\w+\s+)*(" + _NAME + r")(?!\w)")
_ENV_NAME = re.compile(_NAME)
_LITERAL = re.compile(r"^[\w ./:@=+,~%-]*$")


_PROGRAM_OPTS = ("--ext-diff", "--textconv", "--no-verify")
_SHORT_N = re.compile(r"-[a-zA-Z]*n[a-zA-Z]*")  # commit -n, also in a cluster (-an)


def _runs_program(op: str, args: list[str]) -> bool:
    """``--ext-diff`` / ``--textconv`` on any local op, ``commit --no-verify`` / ``-n`` (the hooks are skipped)."""
    for w in args:
        if w == "--":
            break
        if w.split("=")[0] in _PROGRAM_OPTS or (op == "commit" and _SHORT_N.fullmatch(w)):
            return True
    return False


def part_action(part: str) -> str | None:
    """``vcs.push`` / ``vcs.sync`` / ``vcs.other`` for a normalised bash part that runs git with a subcommand
    outside ``LOCAL_GIT_OPS``; None for anything else (including a git part that is local)."""
    words = part.split()
    if not words or words[0] != "git":
        return None
    op = words[1].lower() if len(words) > 1 else ""
    if op == "grep" and any(w.startswith(("-O", "--open-files-in-pager")) for w in words[2:]):
        return OTHER  # the pager is a program
    if op in LOCAL_GIT_OPS and _runs_program(op, words[2:]):
        return OTHER  # an external diff / text filter or a skipped hook is a program the repository names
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
    base = head.rsplit("/", 1)[-1]
    if head in ("source", "."):
        return True
    if _INTERPRETERS.fullmatch(base):
        # a script file, a module (``python3 -m x``) or stdin (``curl x | sh``); inline code (``-c``, ``-e``) is
        # unpacked by the scan or a known limit (SM doc section 9)
        return not {"-c", "-e", "-r", "-p", "--eval", "-V", "--version"} & set(words)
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


def is_literal(part: str) -> bool:
    """A part made only of plain words: no substitution, glob, redirect or quoting that hides what runs."""
    return bool(_LITERAL.match(part))


def git_env_vectors(command: str, env: dict | None = None) -> list[str]:
    """Names set (prefix assignment, export, ``env``, the tool's ``env`` argument) that make a git command run
    another program, when the command line has a git part. Only ``_ENV_OK`` names are harmless."""
    parts = deny_subjects(command[:PREFIX_SCAN_CHARS])[0]
    if not any(p.split()[:1] == ["git"] for p in parts) and not _GIT_WORD.search(command):
        return []
    names = [m.group(1) or m.group(2) for m in _ENV_MENTION.finditer(command)] + [str(k) for k in (env or {})]
    return sorted({n for n in names if n not in _ENV_OK and _ENV_NAME.fullmatch(n)})
