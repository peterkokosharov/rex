# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): the options of ``rexlib.cli.workflow``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TextIO

from ..gateway import GatewayOptions
from ..loop import Limits, ToolPolicy
from ..storage import Storage

DEFAULT_PROMPT = "rex › "


@dataclass(frozen=True)
class CliOptions:
    """Everything ``workflow`` takes besides the gateway configuration, the container and the tools.

    - ``policy``: a ``ToolPolicy`` (its ``decide`` is used; its ``ask`` is replaced by the prompt unless set), or a
      table ``tool name -> "auto" | "ask" | "forbid"`` (``"allow"`` / ``"deny"`` too; ``"*"`` = every other tool).
      None: every tool asks.
    - ``outward``: names of tools that act outside the machine (network, mail, ...). They always ask, even when the
      policy allows them, and offer no "always". A tool with the attribute ``outward = True`` counts too.
    - ``storage`` / ``gateway_options``: passed to the ``Gateway`` (``storage`` replaces the one in
      ``gateway_options``); ``gateway_options.providers`` is where tests put a ``FakeProvider``.
    - ``target``: the class or model id to start with (None = the first class of the configuration).
    - ``system``: an optional system prompt; ``limits``: the loop's limits per answer; ``stream``: stream answers.
    - ``prompt``, ``input_fn`` (shows the prompt, returns one line; raises ``EOFError`` / ``KeyboardInterrupt``)
      and ``output`` (None = ``sys.stdout`` at call time).
    """

    policy: ToolPolicy | Mapping[str, str] | None = None
    outward: frozenset[str] = frozenset()
    storage: Storage | None = None
    gateway_options: GatewayOptions | None = None
    target: str | None = None
    system: str | None = None
    prompt: str = DEFAULT_PROMPT
    input_fn: Callable[[str], str] = input
    output: TextIO | None = None
    limits: Limits = field(default_factory=Limits)
    stream: bool = True
