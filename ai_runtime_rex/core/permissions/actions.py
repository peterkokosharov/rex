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

from .vcs_remote import remote_actions
from .git_subject import GitSubject, git_subject  # noqa: F401
from .base import PermissionResult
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
        if kind == "read":
            return "vcs.read"
        return "vcs.branch" if args.get("operation") == "checkout" else "vcs.commit"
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
    """``check(action)``: the verdict for an action: the rules' verdict, plus ``vcs.push`` / ``vcs.sync`` in bash.

    A bash command that pushes or syncs with a remote is denied by default, in every mode (the old regex ran only
    in local mode and only for push). The opt-in is a rule that names it: an allow rule with a spec (an ask rule
    or a deny rule decided before this).
    """

    def __init__(self, rules: PermissionRules) -> None:
        self.rules = rules

    def check(self, action: Action, mode: str = MODE_LOCAL) -> RuleVerdict:
        verdict = self.rules.evaluate(action.tool, action.args, mode)
        if action.tool != "bash" or verdict.source in ("deny", "ask") or (
                verdict.source == "allow" and "(" in (verdict.rule or "")):
            return verdict
        remote = remote_actions(str(action.args.get("command", "")))
        if not remote:
            return verdict
        what = "git push" if remote[0] == "vcs.push" else "git fetch / pull / remote add"
        return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None,
                           f"Permission denied ({remote[0]}: {what} is not allowed from the agent by default; "
                           "an allow rule such as bash(git push*) opts in)")
