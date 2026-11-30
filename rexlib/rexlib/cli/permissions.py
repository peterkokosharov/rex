# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): tool permissions of ``rexlib.cli``: the app's policy, outward tools, the question.

``Permissions(policy, tools, console, ...)`` builds the ``ToolPolicy`` the loop gets (``tool_policy()``):

- the decision comes from the app: a ``ToolPolicy.decide`` or a table ``tool -> auto | ask | forbid``; without
  either every tool asks (a prompt is no place for silent writes);
- an outward tool (``CliOptions.outward`` or ``tool.outward = True``) always asks, also when allowed;
- an "always" answer allows the same tool with exactly the same arguments (``always_key``: the tool name and the
  arguments as sorted JSON, never the display summary, which may hide a second line) for the rest of the session
  (in this object, never on disk); outward tools never offer it;
- the question: ``Permission needed: <summary>``, the full detail of the call (``Tool.describe(args)[1]``: the
  whole command, the text to write; clipped to ``DETAIL_LINES`` lines of ``DETAIL_WIDTH`` characters with a
  "(N more lines)" note) and ``Allow? [y] once  [a] always  [N] deny:``; Enter, any other answer and EOF deny;
  Ctrl-C cancels the whole turn. When nobody can answer (``interactive`` false) an ask is denied unasked;
- every denial prints one line with the reason, so the user sees what the model was refused.

All of it is printed through the console, which removes control characters (``console.clean``).
"""

from __future__ import annotations

import dataclasses
import json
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
DETAIL_LINES = 20
DETAIL_WIDTH = 200


def mode_table(table: Mapping[str, str]) -> dict[str, Decision]:
    """``tool -> auto | ask | forbid`` checked; a ``ValueError`` names the bad entry."""
    out: dict[str, Decision] = {}
    for name, mode in table.items():
        decision = MODES.get(str(mode).strip().lower())
        if decision is None:
            raise ValueError(f"policy[{name!r}] = {mode!r}; expected one of {', '.join(MODES)}")
        out[str(name)] = decision
    return out


def always_key(name: str, args: Mapping[str, Any]) -> tuple[str, str]:
    """What an "always" answer remembers: the tool and its full arguments (sorted JSON)."""
    return name, json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)


def clip_detail(detail: str, summary: str) -> list[str]:
    """The lines of a call's detail for the question (none when it is empty or only repeats the summary)."""
    lines = detail.strip().splitlines()
    if not lines or detail.strip() == summary.strip():
        return []
    shown = [line if len(line) <= DETAIL_WIDTH else line[:DETAIL_WIDTH] + " ..." for line in lines[:DETAIL_LINES]]
    if len(lines) > DETAIL_LINES:
        shown.append(f"({len(lines) - DETAIL_LINES} more lines)")
    return shown


class Permissions:
    """The session's permission state; see the module docstring."""

    def __init__(self, policy: ToolPolicy | Mapping[str, str] | None, tools: Mapping[str, Tool],
                 console: Console, *, outward: frozenset[str] = frozenset(), interactive: bool = True) -> None:
        self.base = policy if isinstance(policy, ToolPolicy) else ToolPolicy()
        self.table = mode_table(policy) if isinstance(policy, Mapping) else None
        self.tools, self.console, self.interactive = tools, console, interactive
        self.outward = frozenset(outward) | {n for n, t in tools.items() if getattr(t, "outward", False) is True}
        self.always: set[tuple[str, str]] = set()  # always_key() of each "always" answer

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

    def describe(self, call: ToolCall, args: dict[str, Any]) -> tuple[str, str]:
        """(summary, detail) of a call from the tool's ``describe``."""
        name = str(call.function.get("name") or "")
        tool = self.tools.get(name)
        try:
            summary, detail = tool.describe(args) if tool is not None else default_describe(name, args)
            return str(summary), str(detail or "")
        except Exception:  # a broken describe must not break the question
            return name, json.dumps(args, ensure_ascii=False, default=str)

    def summary(self, call: ToolCall, args: dict[str, Any]) -> str:
        return self.describe(call, args)[0]

    def decide(self, call: ToolCall, args: dict[str, Any]) -> tuple[Decision, str]:
        name = str(call.function.get("name") or "")
        decision, reason = self._app_decision(call, args, name)
        if decision == Decision.ALLOW and name in self.outward:
            decision, reason = Decision.ASK, "outward action"
        if decision == Decision.ASK and name not in self.outward and always_key(name, args) in self.always:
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
        """The question; True = allowed. An "always" answer is remembered for the session; Ctrl-C propagates
        (``KeyboardInterrupt``: the turn is cancelled)."""
        name = str(call.function.get("name") or "")
        summary, detail = self.describe(call, args)
        outward = name in self.outward
        self.console.line(f"Permission needed: {summary}", YELLOW)
        for line in clip_detail(detail, summary):
            self.console.line(f"  {line}")
        try:
            answer = self.console.read(QUESTION_ONCE if outward else QUESTION).strip().lower()
        except (EOFError, KeyboardInterrupt) as exc:
            self.console.at_line_start = False  # input() left the cursor after the question
            self.console.end_line()
            if isinstance(exc, KeyboardInterrupt):
                raise
            answer = ""
        if answer in ("a", "always") and not outward:
            self.always.add(always_key(name, args))
            return True
        if answer in ("y", "yes", "a", "always"):
            return True
        self.console.note(f"· {summary}: denied")
        return False
