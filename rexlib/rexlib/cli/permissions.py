# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): tool permissions of ``rexlib.cli``: the app's policy, outward tools, the question.

``Permissions(policy, tools, console, ...)`` builds the ``ToolPolicy`` the loop gets (``tool_policy()``):

- the decision comes from the app: a ``ToolPolicy.decide`` or a table ``tool -> auto | ask | forbid``; without
  either every tool asks (a prompt is no place for silent writes);
- an outward tool (``CliOptions.outward`` or ``tool.outward = True``) always asks, also when allowed;
- an "always" answer allows the same tool with the same call summary for the rest of the session (in this
  object, never on disk); outward tools never offer it;
- the question: ``Permission needed: <summary>`` and ``Allow? [y] once  [a] always  [N] deny:``; Enter, any other
  answer, EOF and Ctrl-C deny. When nobody can answer (``interactive`` false) an ask is denied without a question;
- every denial prints one line with the reason, so the user sees what the model was refused.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from ..loop import Decision, ToolPolicy
from ..messages import ToolCall
from ..tools.base import Tool, default_describe
from .console import YELLOW, Console

MODES: Mapping[str, Decision] = MappingProxyType({
    "auto": Decision.ALLOW, "allow": Decision.ALLOW, "ask": Decision.ASK, "forbid": Decision.DENY,
    "deny": Decision.DENY,
})
QUESTION = "Allow? [y] once  [a] always  [N] deny: "
QUESTION_ONCE = "Allow? [y] once  [N] deny: "
NOBODY = "needs approval and nobody can answer here"


def mode_table(table: Mapping[str, str]) -> dict[str, Decision]:
    """``tool -> auto | ask | forbid`` checked; a ``ValueError`` names the bad entry."""
    out: dict[str, Decision] = {}
    for name, mode in table.items():
        decision = MODES.get(str(mode).strip().lower())
        if decision is None:
            raise ValueError(f"policy[{name!r}] = {mode!r}; expected one of {', '.join(MODES)}")
        out[str(name)] = decision
    return out


class Permissions:
    """The session's permission state; see the module docstring."""

    def __init__(self, policy: ToolPolicy | Mapping[str, str] | None, tools: Mapping[str, Tool],
                 console: Console, *, outward: frozenset[str] = frozenset(), interactive: bool = True) -> None:
        self.base = policy if isinstance(policy, ToolPolicy) else ToolPolicy()
        self.table = mode_table(policy) if isinstance(policy, Mapping) else None
        self.tools, self.console, self.interactive = tools, console, interactive
        self.outward = frozenset(outward) | {n for n, t in tools.items() if getattr(t, "outward", False) is True}
        self.always: set[tuple[str, str]] = set()

    def tool_policy(self) -> ToolPolicy:
        """The policy for ``RunOptions.tool_policy`` (enabled tools, caps and timeouts kept from the app's)."""
        return dataclasses.replace(self.base, decide=self.decide, ask=self.base.ask or self.ask)

    def mode(self, name: str) -> str:
        """What ``/tools`` shows for a tool: auto, ask, forbid, "policy" (the app decides per call), plus outward."""
        if self.table is not None:
            decision = self.table.get(name, self.table.get("*", Decision.ASK))
            shown = {Decision.ALLOW: "auto", Decision.ASK: "ask", Decision.DENY: "forbid"}[decision]
        else:
            shown = "policy" if self.base.decide is not None else "ask"
        return f"{shown}, outward: always asks" if name in self.outward else shown

    def summary(self, call: ToolCall, args: dict[str, Any]) -> str:
        name = str(call.function.get("name") or "")
        tool = self.tools.get(name)
        try:
            return (tool.describe(args) if tool is not None else default_describe(name, args))[0]
        except Exception:  # a broken describe must not break the question
            return name

    def decide(self, call: ToolCall, args: dict[str, Any]) -> tuple[Decision, str]:
        name = str(call.function.get("name") or "")
        decision, reason = self._app_decision(call, args, name)
        if decision == Decision.ALLOW and name in self.outward:
            decision, reason = Decision.ASK, "outward action"
        if decision == Decision.ASK and name not in self.outward and (name, self.summary(call, args)) in self.always:
            return Decision.ALLOW, "allowed always (this session)"
        if decision == Decision.ASK and not self.interactive:
            decision, reason = Decision.DENY, NOBODY
        if decision == Decision.DENY:
            self.console.note(f"· {self.summary(call, args)}: denied ({reason or 'policy'})")
        return decision, reason

    def _app_decision(self, call: ToolCall, args: dict[str, Any], name: str) -> tuple[Decision, str]:
        if self.table is not None:
            return self.table.get(name, self.table.get("*", Decision.ASK)), "policy"
        if self.base.decide is None:
            return Decision.ASK, ""
        raw = self.base.decide(call, args)
        value, reason = (raw[0], str(raw[1])) if isinstance(raw, tuple) else (raw, "")
        return Decision(value), reason

    def ask(self, call: ToolCall, args: dict[str, Any]) -> bool:
        """The question; True = allowed. An "always" answer is remembered for the session."""
        name = str(call.function.get("name") or "")
        summary = self.summary(call, args)
        outward = name in self.outward
        self.console.line(f"Permission needed: {summary}", YELLOW)
        try:
            answer = self.console.read(QUESTION_ONCE if outward else QUESTION).strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
            self.console.write("\n")  # input() left the cursor after the question
        if answer in ("a", "always") and not outward:
            self.always.add((name, summary))
            return True
        if answer in ("y", "yes", "a", "always"):
            return True
        self.console.note(f"· {summary}: denied")
        return False
