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
  (in this object, never on disk);
- the question: ``Permission needed: <summary>`` (marked when the full text follows below), the full detail of
  the call (``Tool.describe(args)[1]``) made visible by ``rexlib.cli.render`` (invisible characters as
  ``<U+XXXX>``, long blank runs as ``<300 spaces>``, long lines wrapped, never cut), at most ``DETAIL_LINES``
  lines. When lines are left out, a warning says how many lines and characters are hidden, ``[v] view all``
  prints everything and asks again, and "always" is not offered. ``Allow? [y] once  [a] always  [N] deny:``;
  Enter, any other answer, an "a" where "always" is not offered (outward tools, hidden text) and EOF deny;
  Ctrl-C cancels the whole turn. When nobody can answer (``interactive`` false) an ask is denied unasked;
- every denial prints one line with the reason, so the user sees what the model was refused.

All of it is printed through the console, which also removes control characters (``console.clean``).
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
from .render import DETAIL_LINES, DETAIL_WIDTH, Detail, render_detail, visible_line

__all__ = ["DETAIL_LINES", "DETAIL_WIDTH", "MODES", "NOBODY", "Permissions", "always_key", "mode_table", "question"]

MODES: Mapping[str, Decision] = MappingProxyType({
    "auto": Decision.ALLOW, "allow": Decision.ALLOW, "ask": Decision.ASK, "forbid": Decision.DENY,
    "deny": Decision.DENY,
})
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


def always_key(name: str, args: Mapping[str, Any]) -> tuple[str, str]:
    """What an "always" answer remembers: the tool and its full arguments (sorted JSON)."""
    return name, json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)


def question(*, always: bool, view: bool) -> str:
    """The answer line: ``[a] always`` only when allowed, ``[v] view all`` only when text is hidden."""
    return ("Allow? [y] once" + ("  [a] always" if always else "") + ("  [v] view all" if view else "")
            + "  [N] deny: ")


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
        """(summary, detail) of a call from the tool's ``describe``, as the tool gave them."""
        name = str(call.function.get("name") or "")
        tool = self.tools.get(name)
        try:
            summary, detail = tool.describe(args) if tool is not None else default_describe(name, args)
            return str(summary), str(detail or "")
        except Exception:  # a broken describe must not break the question
            return name, json.dumps(args, ensure_ascii=False, default=str)

    def summary(self, call: ToolCall, args: dict[str, Any]) -> str:
        """The summary made visible (``<U+XXXX>`` markers, blank runs collapsed)."""
        return visible_line(self.describe(call, args)[0])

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
        raw_summary, raw_detail = self.describe(call, args)
        summary, detail = visible_line(raw_summary), render_detail(raw_detail, raw_summary)
        always_ok = name not in self.outward and not detail.hidden_lines
        self._show(summary, detail)
        answer = self._answer(question(always=always_ok, view=bool(detail.hidden_lines)), detail)
        if answer in ("a", "always") and always_ok:
            self.always.add(always_key(name, args))
            return True
        if answer in ("y", "yes"):
            return True
        self.console.note(f"· {summary}: denied")
        return False

    def _show(self, summary: str, detail: Detail) -> None:
        mark = " (full text below)" if detail.all_lines else ""
        if detail.hidden_lines:
            mark = " (clipped: see the warning below)"
        self.console.line(f"Permission needed: {summary}{mark}", YELLOW)
        for line in detail.lines:
            self.console.line(f"  {line}")
        if detail.hidden_lines:
            self.console.line(f"WARNING: {detail.hidden_lines} lines / {detail.hidden_chars} characters hidden; "
                              "[v] shows everything before you decide", YELLOW)

    def _answer(self, prompt: str, detail: Detail) -> str:
        """Read the answer; ``v`` prints every line and asks again; EOF = deny, Ctrl-C propagates."""
        while True:
            try:
                answer = self.console.read(prompt).strip().lower()
            except (EOFError, KeyboardInterrupt) as exc:
                self.console.at_line_start = False  # input() left the cursor after the question
                self.console.end_line()
                if isinstance(exc, KeyboardInterrupt):
                    raise
                return ""
            if answer not in ("v", "view") or not detail.hidden_lines:
                return answer
            for line in detail.all_lines:
                self.console.line(f"  {line}")
