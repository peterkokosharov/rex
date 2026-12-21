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

from .vcs_remote import analyse, git_env_vectors, is_literal, part_op
from .git_files import escaping_file
from .git_subject import GitSubject, git_subject  # noqa: F401
from .base import PermissionResult
from . import secret_paths
from .arg_check import arg_problem
from .bash_policy import BashVerdict, bash_verdict
from .cmd_overrides import for_workspace
from .rules import MODE_LOCAL, PermissionRules, RuleVerdict, _fileops_op, _subjects, classify

SUBJECT_PATH, SUBJECT_URL, SUBJECT_REPO, SUBJECT_CMD, SUBJECT_SERVER, SUBJECT_OTHER = (
    "path", "url", "repo", "cmd", "server", "other")
_FS_SEARCH = {"list": "fs.search", "glob": "fs.search", "grep": "fs.search", "read": "fs.read",
              "delete": "fs.delete"}


SKIP_OPAQUE = ("Permission denied (command cannot be checked: command word built at run time, $(...), backticks or a "
               "script file; refused while permissions are skipped, rerun without --dangerously-skip-permissions "
               "to be asked)")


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


def _names_op(rule: Any, op: str) -> bool:
    """Does an allow / ask rule NAME this git operation (``bash(git push*)``, ``git(push*)``)? ``bash(*)`` and
    ``bash(git *)`` do not."""
    spec = (rule.spec or "").lower().strip()
    spec = spec[4:].lstrip() if rule.tool in ("bash", "git") and spec.startswith("git ") else spec
    return rule.tool in ("bash", "git") and bool(op) and spec.startswith(op) and not spec[len(op):][:1].isalnum()


class _ProfileBashAllow:
    """The value of ``permissions.profile_bash_allow`` that only a role profile can write: an object, so a
    config file, ``.env`` or an environment variable (text, numbers, booleans) can never produce it."""

    def __repr__(self) -> str:
        return "PROFILE_BASH_ALLOW"

    def __copy__(self) -> "_ProfileBashAllow":
        return self

    def __deepcopy__(self, memo: Any) -> "_ProfileBashAllow":
        return self


PROFILE_BASH_ALLOW = _ProfileBashAllow()


class SecurityManager:
    """``check(action)``: the verdict for an action: the rules' verdict, plus the remote-git check in bash.

    A bash part that runs git outside the local set (push, fetch, pull, send-pack, subtree, remote update,
    aliases ...) is denied by default in every mode, part by part. The opt-in per part is an allow rule that
    names its git operation, or an ask rule that names it (then it asks). A deny rule was decided before. A part
    with a non-literal command word or a script file is never allowed: an allow becomes an ask.
    """

    def __init__(self, rules: PermissionRules, bash_asks: bool = False, skip: bool = False, shell: str | None = None,
                 lists: bool = False) -> None:
        self.rules = rules
        self.shell = shell  # kind of the shell that runs bash commands (sh, bash, powershell, cmd); None = not known
        self.skip = skip  # --dangerously-skip-permissions: secret folders and opaque bash are denied, not asked
        self.bash_asks = bash_asks  # step 14: shell.exec never auto-allows (the gate sets it; a role profile may not)
        self.lists = lists  # step 7g: bash asks / allows by the allowed list (the gate sets it); else bash_asks decides

    def check(self, action: Action, mode: str = MODE_LOCAL) -> RuleVerdict:
        """Fail closed: bad argument types and any exception while checking are a deny, never an allow."""
        try:
            problem = arg_problem(action.tool, action.args)
            if problem:
                return RuleVerdict(PermissionResult.DENY, "other", "deny", None, problem)
            bv = None
            if action.tool == "bash":  # the lists: denied word / head first, in every mode
                bv = bash_verdict(str(action.args.get("command", "")), self.shell,
                                 for_workspace(self.rules.workspace), self.rules.workspace)
                if bv.decision == "deny":
                    return RuleVerdict(PermissionResult.DENY, "other", "deny", None, bv.reason)
                if bv.decision == "allow" and action.args.get("env"):  # LD_PRELOAD, PATH ...: changes what runs
                    bv = BashVerdict("ask", "sets environment variables for the command")
                if (bv.opaque or bv.strict) and self.skip:  # too complex to follow / opted-in sudo: asked normally, refused when skipped
                    return RuleVerdict(PermissionResult.DENY, "other", "deny", None,
                                       SKIP_OPAQUE if bv.opaque else f"Permission denied ({bv.reason}; refused while permissions are skipped)")
            return self._check(action, mode, bv if self.lists else None)
        except Exception as exc:
            return RuleVerdict(PermissionResult.DENY, "other", "error", None,
                               f"Permission denied (internal check error: {type(exc).__name__}; refused to be safe)")

    def _check(self, action: Action, mode: str, bv: BashVerdict | None = None) -> RuleVerdict:
        verdict = self._scan(action, self.rules.evaluate(action.tool, action.args, mode), mode)
        if action.tool != "bash" or verdict.decision == PermissionResult.DENY:
            return verdict
        if bv is None:  # without the lists a bash call never auto-allows (unless a role profile)
            if self.bash_asks and verdict.decision == PermissionResult.ALLOW:
                return RuleVerdict(PermissionResult.ASK, verdict.kind, "unsafe", None,
                                   "shell.exec always asks: bash is the last resort and is never auto-allowed")
            return verdict
        if bv.decision == "ask":  # sticky: --dangerously-skip-permissions does not answer it (source "list")
            if verdict.decision == PermissionResult.ALLOW and not self.bash_asks:  # a role profile's own allow
                return verdict
            specific = verdict.reason if verdict.decision == PermissionResult.ASK and verdict.source != "default" else ""
            return RuleVerdict(PermissionResult.ASK, verdict.kind, "list", bv.head or None,
                               f"{specific}; {bv.reason}" if specific else bv.reason)
        if verdict.decision == PermissionResult.ASK and verdict.source == "default":  # on the allowed list: no question
            return RuleVerdict(PermissionResult.ALLOW, verdict.kind, "default", None, "")
        return verdict

    def _scan(self, action: Action, verdict: RuleVerdict, mode: str) -> RuleVerdict:
        if verdict.decision == PermissionResult.DENY:
            return verdict
        secret = self._secret(action, verdict)
        if secret is not None:
            return secret
        if action.tool == "git" and (bad := escaping_file(action.args)):
            return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None,
                               f"Permission denied (git: '{bad}' is outside the workspace)")
        if action.tool != "bash":
            return verdict
        if self.skip and verdict.source == "unsafe" and verdict.decision == PermissionResult.ASK:
            return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None, SKIP_OPAQUE + f" ({verdict.reason})")
        bad_env = git_env_vectors(str(action.args.get("command", "")), action.args.get("env"))
        if bad_env:
            return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None,
                               f"Permission denied (vcs.other: {', '.join(bad_env)} can make git run another "
                               "program; it is denied like git -c core.sshCommand)")
        found, opaque = analyse(str(action.args.get("command", "")))
        for name, part in found:
            if not self._opted_in(part, mode):
                return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None,
                                   f"Permission denied ({name}: '{part}' may reach a git remote or run unknown git "
                                   "code; an allow rule (a role profile) or an ask rule that names the operation, such as "
                                   "bash(git push*), opts in; the local bash tool still refuses git push, push by hand)")
        if opaque and self.skip:
            return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None, SKIP_OPAQUE)
        if opaque and verdict.decision == PermissionResult.ALLOW:
            return RuleVerdict(PermissionResult.ASK, verdict.kind, "unsafe", None,
                               "Command word built at run time or a script file: cannot be checked")
        return verdict

    def _secret(self, action: Action, verdict: RuleVerdict) -> RuleVerdict | None:
        """Secret folders and files (7k): skip denies, normal mode asks, both unless an allow rule names the file."""
        names = secret_paths.secret_names(action.tool, action.args)
        if not names or (verdict.source == "allow" and secret_paths.rule_names(verdict.rule, names)):
            return None
        if self.skip:
            return RuleVerdict(PermissionResult.DENY, verdict.kind, "deny", None, secret_paths.MESSAGE)
        if (action.tool == "fileops" and _fileops_op(action.args) in ("list", "glob")) \
                or (verdict.decision != PermissionResult.ALLOW and verdict.source != "default"):
            return None  # list / glob show names only; an ask or deny rule of the user stands
        return RuleVerdict(PermissionResult.ASK, verdict.kind, "secret", None,
                           f"secret file: {names[0]} may hold passwords, keys or tokens, and what rex reads goes to the model provider")

    def _opted_in(self, part: str, mode: str) -> bool:
        op = part_op(part) or part.split()[0]
        if part.startswith("git ...") or not is_literal(part):  # the opt-in covers literal, analysable parts only
            return False
        return any(_names_op(r, op) and r.matches_subject("bash", part) for r in self.rules.allow + self.rules.ask)
