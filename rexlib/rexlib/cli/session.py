# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): one ``rexlib.cli`` session: its state and one turn (a question, a streamed answer, tools)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..gateway import Gateway
from ..loop import LoopHooks, RunOptions, RunResult, RunStatus, parse_arguments, run
from ..messages import ToolCall
from ..tools.base import Tool, ToolResult
from .console import CYAN, Console
from .options import CliOptions
from .permissions import Permissions

CANCELLED = "cancelled (Ctrl-C again at the prompt to quit)"


@dataclass
class Session:
    """What one ``workflow`` run keeps: the gateway, the tools, the target, the conversation and the spend at start."""

    gateway: Gateway
    tools: dict[str, Tool]
    console: Console
    permissions: Permissions
    options: CliOptions
    target: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    spent_at_start: float = 0.0

    def fresh_messages(self) -> list[dict[str, Any]]:
        """The conversation of a new session: only the system prompt, when there is one."""
        return [{"role": "system", "content": self.options.system}] if self.options.system else []

    def spent_today(self) -> dict[str, float]:
        """Today's spend per class (the gateway's ledger)."""
        return {name: self.gateway.spent_today(name) for name in self.gateway.config.classes}


def turn(session: Session, text: str) -> bool:
    """Send ``text`` and stream the answer; False when Ctrl-C cancelled it. A cancelled or failed turn is
    dropped from the conversation; a finished one (also one stopped by a limit) is kept. Note: tools that ran
    before a cancel or a failure keep their effects (a file written stays written), but the conversation no longer
    records them, so the model does not know about them in the next turn."""
    asked = [*session.messages, {"role": "user", "content": text}]
    console = session.console
    try:
        result = run(session.gateway.provider(session.target), asked, list(session.tools.values()),
                     _hooks(session), options=_run_options(session))
    except KeyboardInterrupt:
        console.end_line()
        console.note(CANCELLED)
        return False
    if not session.options.stream:  # every new assistant text, also the words before a tool call
        for message in result.messages[len(asked):]:
            if message.get("role") == "assistant" and isinstance(message.get("content"), str):
                console.write(message["content"])
                console.end_line()
    console.end_line()
    _report(session, result)
    return True


def _run_options(session: Session) -> RunOptions:
    return RunOptions(limits=session.options.limits, tool_policy=session.permissions.tool_policy(),
                      stream=session.options.stream)


def _hooks(session: Session) -> LoopHooks:
    console = session.console
    on_token: Callable[[str], None] | None = console.write if session.options.stream else None
    return LoopHooks(on_token=on_token, around_tool=lambda call, proceed: _around_tool(session, call, proceed))


def _around_tool(session: Session, call: ToolCall, proceed: Callable[..., ToolResult]) -> ToolResult:
    """One summary line per tool call that runs (never its result: it may hold anything)."""
    args, _ = parse_arguments(call.function.get("arguments"))
    session.console.line(f"· {session.permissions.summary(call, args)}", CYAN)
    result = proceed()
    if not result.success:
        session.console.note(f"  failed: {str(result.error or '')[:200]}")
    return result


def _report(session: Session, result: RunResult) -> None:
    """Keep a finished turn, report a failed or limited one."""
    console = session.console
    if result.status == RunStatus.ERROR:
        console.error(f"Error: {result.error if result.error is not None else result.reason}")
        return  # dropped from the conversation: a retry starts from the same place
    session.messages = list(result.messages)
    if result.status != RunStatus.COMPLETE:
        console.note(f"[{result.status.value}] {result.reason}".rstrip())
