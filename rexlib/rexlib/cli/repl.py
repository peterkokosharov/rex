# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): ``workflow``, the line-based prompt loop of ``rexlib.cli``."""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Iterable

from ..container import Container
from ..gateway import Gateway, GatewayConfig, GatewayOptions
from ..tools.base import Tool
from ..tools.registry import ToolRegistry
from .commands import HINT, dispatch
from .console import Console
from .options import CliOptions
from .permissions import Permissions
from .session import Session, turn

ARMED = "(Ctrl-C again to quit)"


def workflow(config: GatewayConfig, container: Container, *, tools: ToolRegistry | Iterable[Tool] = (),
             options: CliOptions | None = None) -> int:
    """Run the prompt until ``/quit``, EOF or a second Ctrl-C; returns the exit code (0).

    ``config`` builds the session's ``Gateway`` (closed at the end); ``container.interactive`` decides colours, the
    echo of lines read and whether permission questions can be asked at all. See the package docstring."""
    opts = options or CliOptions()
    console = Console(opts.output if opts.output is not None else sys.stdout, opts.input_fn,
                      colour=container.interactive, echo=not container.interactive)
    table = _tool_table(tools)
    with Gateway(config, _gateway_options(opts, console)) as gateway:
        target = opts.target or next(iter(config.classes), None) or gateway.targets()[0]
        if target not in gateway.targets():
            raise ValueError(f"unknown target {target!r}; known: {', '.join(gateway.targets())}")
        permissions = Permissions(opts.policy, table, console, outward=opts.outward,
                                  interactive=container.interactive)
        session = Session(gateway, table, console, permissions, opts, target)
        session.messages = session.fresh_messages()
        session.spent_at_start = sum(session.spent_today().values())
        console.note(HINT)
        return _loop(session)


def _loop(session: Session) -> int:
    console, armed = session.console, False
    while True:
        try:
            line = console.read(session.options.prompt).strip()
        except EOFError:
            console.write("\n")
            return 0
        except KeyboardInterrupt:
            console.write("\n")
            if armed:
                return 0
            armed = True
            console.note(ARMED)
            continue
        armed = False
        if not line:
            continue
        try:
            if line.startswith("/"):
                if dispatch(session, line):
                    return 0
            elif not turn(session, line):
                armed = True  # the answer was cancelled: one more Ctrl-C at the prompt quits
        except KeyboardInterrupt:  # in a slash command
            console.end_line()
            armed = True
        except Exception as exc:  # a bug in a tool, a policy or a command must not end the session
            console.error(f"Error: {type(exc).__name__}")


def _gateway_options(opts: CliOptions, console: Console) -> GatewayOptions:
    """The app's gateway options with the storage put in, and gateway notices printed as notes."""
    base = opts.gateway_options or GatewayOptions()
    storage = opts.storage if opts.storage is not None else base.storage
    notice = base.notice if base.notice is not None else (lambda text: console.note(f"note: {text}"))
    return dataclasses.replace(base, storage=storage, notice=notice)


def _tool_table(tools: ToolRegistry | Iterable[Tool]) -> dict[str, Tool]:
    if isinstance(tools, ToolRegistry):
        found = (tools.get(name) for name in tools.list_tools())
        return {tool.name: tool for tool in found if tool is not None}
    table: dict[str, Tool] = {}
    for tool in tools:
        if tool.name in table:
            raise ValueError(f"two tools named {tool.name!r}")
        table[tool.name] = tool
    return table
