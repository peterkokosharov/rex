# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): the slash commands of ``rexlib.cli``: one table, each command a function of (session, argument).

A command returns True to end the session (``/quit``). Unknown commands print one line and change nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from .console import CYAN
from .session import Session

Command = Callable[[Session, str], bool]
HINT = "Commands: /help /tools /cost /model /reset /quit  |  Ctrl+C interrupts, Ctrl+D exits"


def _help(session: Session, arg: str) -> bool:
    for names, text in HELP:
        session.console.line(f"  {names:<22} {text}")
    return False


def _tools(session: Session, arg: str) -> bool:
    if not session.tools:
        session.console.line("no tools: plain chat")
        return False
    width = max(len(name) for name in session.tools)
    for name, tool in session.tools.items():
        first = (tool.description or "").strip().splitlines()[0] if (tool.description or "").strip() else ""
        session.console.line(f"  {name:<{width}}  [{session.permissions.mode(name)}]  {first[:90]}")
    return False


def _cost(session: Session, arg: str) -> bool:
    spent = session.spent_today()
    total = sum(spent.values())
    for name, usd in spent.items():
        session.console.line(f"  {name:<16} ${usd:.4f} today")
    session.console.line(f"  {'total':<16} ${total:.4f} today, ${max(total - session.spent_at_start, 0.0):.4f} "
                         "this session")
    return False


def _model(session: Session, arg: str) -> bool:
    targets = session.gateway.targets()
    wanted = arg.strip()
    if not wanted:
        classes = set(session.gateway.config.classes)
        for name in targets:
            mark = "*" if name == session.target else " "
            kind = "class" if name in classes else "model"
            session.console.line(f"  {mark} {name:<20} {kind}")
        return False
    if wanted not in targets:
        session.console.error(f"unknown target {wanted!r}; known: {', '.join(targets)}")
        return False
    session.target = wanted
    session.console.line(f"target: {wanted}", CYAN)
    return False


def _reset(session: Session, arg: str) -> bool:
    session.messages = session.fresh_messages()
    session.console.line("new conversation")
    return False


def _quit(session: Session, arg: str) -> bool:
    return True


HELP: tuple[tuple[str, str], ...] = (
    ("/help", "this list"),
    ("/tools", "the tools and whether each runs, asks or is forbidden"),
    ("/cost", "today's spend per class and this session's"),
    ("/model [NAME], /class", "show the targets, or switch to NAME"),
    ("/reset", "start a new conversation"),
    ("/quit, /exit, /q", "leave (also Ctrl+D, or Ctrl+C twice)"),
)

COMMANDS: Mapping[str, Command] = MappingProxyType({
    "help": _help, "tools": _tools, "cost": _cost, "model": _model, "class": _model, "reset": _reset,
    "quit": _quit, "exit": _quit, "q": _quit,
})


def dispatch(session: Session, line: str, commands: Mapping[str, Command] = COMMANDS) -> bool:
    """Run one ``/command [argument]`` line; True ends the session."""
    name, _, arg = line[1:].strip().partition(" ")
    command = commands.get(name.lower())
    if command is None:
        session.console.error(f"unknown command /{name}; /help lists them")
        return False
    return command(session, arg)
