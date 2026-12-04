# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Which bash parts talk to a git remote (SM design step 3): ``vcs.push`` and ``vcs.sync``.

``vcs.push``: ``git push``. ``vcs.sync``: ``git fetch``, ``git pull``, ``git remote add`` / ``set-url``. Both are
denied by default; a rule with a spec (``bash(git push*)`` allow, or an ask rule) is the opt-in. The parts come from
``deny_subjects``: wrappers, ``git -C``, command-line aliases and ``/usr/bin/git`` are already normalised. Best
effort like the rest of the bash scan; the container and the network are the real boundary.
"""

from __future__ import annotations

from .bash_parse import PREFIX_SCAN_CHARS, deny_subjects, too_complex

PUSH = "vcs.push"
SYNC = "vcs.sync"
_SYNC_OPS = {"fetch", "pull"}
_REMOTE_SYNC = {"add", "set-url"}


def part_action(part: str) -> str | None:
    """``vcs.push`` / ``vcs.sync`` when one normalised bash part is such a git command, else None."""
    words = part.split()
    if len(words) < 2 or words[0] != "git":
        return None
    op = words[1].lower()
    if op == "push":
        return PUSH
    if op in _SYNC_OPS or (op == "remote" and len(words) > 2 and words[2].lower() in _REMOTE_SYNC):
        return SYNC
    return None


def remote_actions(command: str) -> list[str]:
    """The remote actions in a bash command, ``vcs.push`` first. A command too big to scan is read up to its first
    ``PREFIX_SCAN_CHARS`` characters."""
    text = command[:PREFIX_SCAN_CHARS] if too_complex(command) else command
    found = {a for a in map(part_action, deny_subjects(text)[0]) if a}
    return sorted(found, key=lambda a: a != PUSH)
