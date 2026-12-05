# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The typed subject of a git tool call (SM design step 2): operation, branch, files; never the commit message."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class GitSubject:
    """A git call: the operation, the branch it names and the files it names."""

    op: str
    branch: str = ""
    files: tuple[str, ...] = ()
    type: str = field(default="repo", init=False)

    @property
    def value(self) -> str:
        """The string ``git(...)`` rule specs match: operation and branch. A commit message or a file name can
        never make ``git(push*)`` match a commit."""
        return (self.op + " " + self.branch).strip()


def git_subject(args: dict[str, Any]) -> GitSubject:
    files = args.get("files") or ()
    files = (files,) if isinstance(files, str) else tuple(str(f) for f in files)
    return GitSubject(str(args.get("operation", "")), str(args.get("branch") or ""), files)
