# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): ``rexlib.cli``, a line-based prompt for any app over a gateway (no curses, stdlib only).

    from rexlib import GatewayConfig, cli, detect_container
    config = GatewayConfig.from_toml("gateway.toml")
    cli.workflow(config, detect_container(channel="cli"), tools=[...])     # prompt "rex › ", loop, tools

- ``workflow(config, container, *, tools=(), options=None) -> int``: builds a ``Gateway`` from ``config``, reads
  lines until ``/quit``, EOF or a second Ctrl-C, and returns 0. A line is a slash command or a question; the
  answer streams through ``gateway.provider(target)`` and ``rexlib.run(..., stream=True)`` (``on_token``), tool
  calls print one summary line each, a failed turn prints one ``Error:`` line (a ``ProviderError`` text, which
  never holds a key) and leaves the conversation as it was.
- ``CliOptions``: policy, outward tools, storage, gateway options, start target, system prompt, prompt text,
  ``input_fn``, ``output``, limits, streaming.
- Slash commands: ``/help``, ``/tools``, ``/cost`` (today per class from ``Gateway.spent_today``, and this
  session), ``/model [NAME]`` = ``/class [NAME]``, ``/reset``, ``/quit`` = ``/exit`` = ``/q``.
- Permissions (``rexlib.cli.permissions``): the app's ``ToolPolicy.decide`` or a table ``tool -> auto | ask |
  forbid``, every tool asks without one; outward tools always ask; "always" lasts for the session and covers
  exactly the same arguments (never just the same summary); the question shows the whole command or text,
  clipped; when the container is not interactive nothing is asked and an ask is denied.
- Ctrl-C: during an answer or at a permission question it cancels the answer; at the prompt the first press
  arms, the second quits (also right after a cancelled answer); any line disarms. EOF quits. Any other exception
  in a turn or a command is one ``Error: <Type>`` line and the session goes on.
- ``paste_input``: an ``input_fn`` that takes a multi-line paste as one prompt (bracketed paste, or lines that arrive
  within a few milliseconds); only on a real terminal. ``rex rt`` uses it; the default ``input_fn`` stays ``input``.
- Outside text (tokens, tool summaries and details, server errors, notices) is printed without control
  characters (``rexlib.cli.console.clean``): no escape sequence from a model or a server reaches the terminal.
- ``container.interactive``: colours on; off: no colours, each line read is echoed (a piped transcript reads
  like a session) and permission questions are denied unasked.

App tier: imports the core and gateway tiers; nothing else in rexlib imports it. Tests drive it with ``input_fn``,
``output`` and ``GatewayOptions(providers={"id": FakeProvider([...])})``.
"""

from .commands import COMMANDS, HELP, HINT, dispatch
from .console import Console
from .options import DEFAULT_PROMPT, CliOptions
from .paste import paste_input
from .permissions import MODES, Permissions
from .repl import workflow
from .session import Session, turn

__all__ = ["COMMANDS", "DEFAULT_PROMPT", "HELP", "HINT", "MODES", "CliOptions", "Console", "Permissions", "Session",
           "dispatch", "paste_input", "turn", "workflow"]
