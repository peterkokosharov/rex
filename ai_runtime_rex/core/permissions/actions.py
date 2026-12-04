# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Typed actions and the security manager facade (SM design 2026-12-04, steps 1-2).

A tool call becomes an ``Action(name, subject, kind)``: ``name`` is ``<capability>.<op>`` from the design's
catalogue (``fs.read``, ``vcs.commit``, ``shell.exec`` ...), ``subject`` is a typed value (``Subject`` or
``GitSubject``), ``kind`` is read / write / exec / network / mcp. ``SecurityManager.check(action)`` is a facade
over :class:`PermissionRules`: the verdict is the rules' verdict for the call the action was made from. The
original ``tool`` and ``args`` ride along because the rules still need them (bash scanning, symlinks, buffer).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .rules import MODE_LOCAL, PermissionRules, RuleVerdict, _fileops_op, _subjects, classify

SUBJECT_PATH, SUBJECT_URL, SUBJECT_REPO, SUBJECT_CMD, SUBJECT_SERVER, SUBJECT_OTHER = (
    "path", "url", "repo", "cmd", "server", "other")
_FS_SEARCH = {"list": "fs.search", "glob": "fs.search", "grep": "fs.search", "read": "fs.read",
              "delete": "fs.delete"}


@dataclass(frozen=True)
class Subject:
    """What an action is about: ``type`` is path / url / repo / cmd / server / other."""

    type: str
    value: str


@dataclass(frozen=True)
class GitSubject:
    """A git call: the operation, the branch it names and the files it names. Never the commit message."""

    op: str
    branch: str = ""
    files: tuple[str, ...] = ()
    type: str = field(default=SUBJECT_REPO, init=False)

    @property
    def value(self) -> str:
        """The string ``git(...)`` rule specs match: operation and branch."""
        return (self.op + " " + self.branch).strip()


def git_subject(args: dict[str, Any]) -> GitSubject:
    files = args.get("files") or ()
    files = (files,) if isinstance(files, str) else tuple(str(f) for f in files)
    return GitSubject(str(args.get("operation", "")), str(args.get("branch") or ""), files)


@dataclass(frozen=True)
class Action:
    """One thing a tool call wants to do. ``tool`` and ``args`` are the call it was made from."""

    name: str
    subject: Subject | GitSubject
    kind: str
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


def _action_name(tool: str, args: dict[str, Any], kind: str) -> str:
    if tool == "fileops":
        return _FS_SEARCH.get(_fileops_op(args), "fs.read" if kind == "read" else "fs.write")
    named = {"edit": "fs.edit", "bash": "shell.exec", "webfetch": "web.fetch", "websearch": "web.search"}
    if tool in named:
        return named[tool]
    if tool == "git":
        return "vcs.read" if kind == "read" else "vcs.commit"
    if tool.startswith("mcp__"):
        return "mcp.call"
    return "tool." + tool


def action_for(tool: str, args: dict[str, Any] | None, workspace: str = ".") -> Action:
    """The typed action of a tool call."""
    args = args or {}
    kind = classify(tool, args)
    if tool == "git":
        subject: Subject | GitSubject = git_subject(args)
    else:
        text = (_subjects(tool, args, workspace) or [""])[0]
        types = {"fileops": SUBJECT_PATH, "edit": SUBJECT_PATH, "webfetch": SUBJECT_URL, "bash": SUBJECT_CMD}
        subject = Subject(SUBJECT_SERVER if tool.startswith("mcp__") else types.get(tool, SUBJECT_OTHER), text)
    return Action(_action_name(tool, args, kind), subject, kind, tool, dict(args))


class SecurityManager:
    """``check(action)``: the verdict for an action; today a facade over :class:`PermissionRules`."""

    def __init__(self, rules: PermissionRules) -> None:
        self.rules = rules

    def check(self, action: Action, mode: str = MODE_LOCAL) -> RuleVerdict:
        return self.rules.evaluate(action.tool, action.args, mode)
