# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""The knobs of one agent loop as values (cleanup plan step 13).

``AgentPolicy`` is *how* a loop runs: its step budget and how tools are offered to the model. The defaults are
the plain command's behaviour (60 steps, tools always offered, the model chooses). The values come from the host:
the plain command reads ``agent.max_steps`` / ``agent.tool_choice`` / ``agent.offer_tools`` from its config
(env ``AI_REX_AGENT__MAX_STEPS`` ... or rex.config ``[agent]``), the orchestrator builds one per role from its
role policies (``ai_runtime_rex.extras.orchestrator.policy``). The engine only reads it.

``LoopOptions`` is *what* a loop is wired to: callbacks, services and its identity in hook events. Both replace
the long flat keyword list of ``AgentLoop``; the flat keywords still work and are mapped onto these values.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, Optional

DEFAULT_MAX_STEPS = 60
TOOL_CHOICES = ("auto", "required", "none")


def truthy(value: Any) -> bool:
    """True for ``True`` and the strings 1 / true / yes / on (any case); config values often arrive as text."""
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class AgentPolicy:
    """Step budget and tool offering of one agent loop.

    ``max_steps``: model requests per user request. ``offer_tools``: send the tool schemas (False = a plain chat
    turn with the tool-less system prompt). ``tool_choice``: the ``tool_choice`` sent while tools are offered
    (``auto`` = the model decides; ``required`` = it must call one; ``none``). ``tool_names``: allowlist of the
    built-in / MCP tools (names or fnmatch globs such as ``mcp__github__*``); None = all.
    """
    max_steps: int = DEFAULT_MAX_STEPS
    offer_tools: bool = True
    tool_choice: str = "auto"
    tool_names: Optional[tuple[str, ...]] = None

    def __post_init__(self) -> None:
        if int(self.max_steps) < 1:
            raise ValueError(f"max_steps must be 1 or more, got {self.max_steps!r}")
        if self.tool_choice not in TOOL_CHOICES:
            raise ValueError(f"tool_choice must be one of {', '.join(TOOL_CHOICES)}, got {self.tool_choice!r}")
        object.__setattr__(self, "max_steps", int(self.max_steps))
        if self.tool_names is not None:
            object.__setattr__(self, "tool_names", tuple(self.tool_names))

    @classmethod
    def from_config(cls, config: Any) -> "AgentPolicy":
        """Read ``agent.max_steps`` (60), ``agent.offer_tools`` (true) and ``agent.tool_choice`` (auto)."""
        choice = config.get("agent.tool_choice", None)
        offer = config.get("agent.offer_tools", None)
        steps = config.get("agent.max_steps", DEFAULT_MAX_STEPS)
        try:
            steps = int(steps)
        except (TypeError, ValueError):
            raise ValueError(f"max_steps must be a whole number, got {steps!r}") from None
        return cls(
            max_steps=steps,
            offer_tools=True if offer is None else truthy(offer),
            tool_choice=str(choice).strip().lower() if choice else "auto",
        )


@dataclass
class LoopOptions:
    """Callbacks, services and identity of one ``AgentLoop`` (every field optional; None = the default).

    Callbacks: ``on_token``, ``on_tool_start``, ``on_tool_end``, ``on_thinking``, ``on_context``. Services:
    ``session_manager``, ``hook_engine``, ``checkpoint_manager``, ``gate``, ``asker``, ``read_tracker``.
    Identity in hook events: ``agent_id``, ``role``, ``depth`` (> 0 = sub-agent: no Ctrl+C handler, no
    SESSION_START). Embedding: ``install_signal_handler`` (False = the host owns Ctrl+C), ``quiet`` (no stderr),
    ``on_notice(severity, text)`` (the engine's notes go there instead of stderr; severity 'info' or 'warning').
    """
    on_token: Optional[Callable[[str], None]] = None
    on_tool_start: Optional[Callable[[str, dict], None]] = None
    on_tool_end: Optional[Callable[[Any], None]] = None
    on_thinking: Optional[Callable[[str], None]] = None
    on_context: Optional[Callable[[dict], None]] = None
    on_notice: Optional[Callable[[str, str], None]] = None
    session_manager: Any = None
    hook_engine: Any = None
    checkpoint_manager: Any = None
    gate: Any = None
    asker: Any = None
    read_tracker: Any = None
    agent_id: str = "default"
    role: str = "CODER"
    depth: int = 0
    install_signal_handler: bool = True
    quiet: bool = False


def resolve_policy(config: Any, policy: Optional[AgentPolicy], options: Optional[LoopOptions],
                   flat: dict[str, Any]) -> tuple[AgentPolicy, LoopOptions]:
    """The policy and options of one loop: ``policy`` or the config's; ``options`` with the flat keywords on top.

    ``flat`` holds ``LoopOptions`` field names plus ``tool_names`` (the policy's allowlist; None keeps the
    policy's). An unknown keyword raises TypeError, like an unknown argument did before. Nothing passed in is
    changed (both values are copied).
    """
    flat = dict(flat)
    tool_names = flat.pop("tool_names", None)
    policy = policy if policy is not None else AgentPolicy.from_config(config)
    if tool_names is not None:
        policy = replace(policy, tool_names=tuple(tool_names))
    opts = options if options is not None else LoopOptions()
    try:
        opts = replace(opts, **flat)
    except TypeError:
        unknown = sorted(set(flat) - set(LoopOptions.__dataclass_fields__))
        raise TypeError(f"AgentLoop() got unexpected keyword argument(s): {', '.join(unknown)}") from None
    return policy, opts
