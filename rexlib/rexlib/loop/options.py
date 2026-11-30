# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The loop's value types: options, limits, tool policy, hooks, statuses and the result."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from ..messages import ToolCall, Usage
from ..providers.errors import ProviderError
from ..tools.base import ToolResult


class RunStatus(str, Enum):
    """Why a run ended."""

    COMPLETE = "complete"        # the model answered without tool calls
    MAX_TOKENS = "max_tokens"    # the model hit its output token limit
    TURN_LIMIT = "turn_limit"    # Limits.max_turns model calls made
    TOKEN_LIMIT = "token_limit"  # Limits.max_input_tokens used
    COST_LIMIT = "cost_limit"    # Limits.cost_cap_usd spent
    TIME_LIMIT = "time_limit"    # Limits.run_timeout passed
    REFUSED = "refused"          # the model or its server refused (content filter)
    STOPPED = "stopped"          # a before_model hook returned Stop()
    ERROR = "error"              # the provider failed; RunResult.error holds the ProviderError


class Decision(str, Enum):
    """A tool policy decision; ``ToolPolicy.decide`` may return these or the plain strings."""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class Stop:
    """Returned by ``before_model`` to end the run (e.g. a budget kept outside the loop)."""

    status: RunStatus = RunStatus.STOPPED
    reason: str = ""


@dataclass(frozen=True)
class Limits:
    """Run limits; ``None`` means no limit. ``max_input_tokens`` counts the whole prompt of every call (input +
    cache reads + cache writes). Timeouts are seconds; each tool timeout is cut to the time left of
    ``run_timeout``. ``cost_cap_usd`` needs ``RunOptions.cost_fn`` or ``RunOptions.prices``."""

    max_turns: int | None = 50
    max_input_tokens: int | None = None
    max_output_tokens_per_call: int | None = None
    cost_cap_usd: float | None = None
    run_timeout: float | None = None
    tool_timeout: float | None = None
    max_tool_result_chars: int | None = None
    max_calls_per_tool: int | None = None
    max_concurrent_tools: int = 1


Decide = Callable[[ToolCall, dict[str, Any]], "Decision | str | tuple[Decision | str, str]"]


@dataclass(frozen=True)
class ToolPolicy:
    """Which tool calls run. ``enabled`` None = every tool given to ``run``; ``max_calls`` and ``timeouts``
    override ``Limits.max_calls_per_tool`` and ``Limits.tool_timeout`` per tool name; ``decide(call, args)`` is the
    generic decision point (a role table, a rule engine, a prompt) and gets copies; ``ask(call, args) -> bool``
    answers ``Decision.ASK``. With ``max_concurrent_tools > 1`` an argument re-check from ``around_tool`` may call
    ``decide`` and ``ask`` from worker threads."""

    enabled: frozenset[str] | None = None
    max_calls: Mapping[str, int] = field(default_factory=dict)
    timeouts: Mapping[str, float] = field(default_factory=dict)
    decide: Decide | None = None
    ask: Callable[[ToolCall, dict[str, Any]], bool] | None = None


@dataclass(frozen=True)
class LoopHooks:
    """Optional callbacks; see ``rexlib.loop``."""

    before_model: Callable[[int, list[dict[str, Any]]], Stop | None] | None = None
    around_tool: Callable[[ToolCall, Callable[..., ToolResult]], ToolResult] | None = None
    on_usage: Callable[[Usage], None] | None = None
    on_token: Callable[[str], None] | None = None


class PriceTable(Protocol):
    """A price table for ``RunOptions.prices``: ``cost(usage, model) -> USD`` of one call. ``run`` prices a zero
    ``Usage`` for ``RunOptions.model`` before the first call, so a table that cannot price that name fails up front
    (``ValueError``). Recommended: ``gateway.prices.for_target(target)`` (a fixed price; a class at its highest
    member price); a plain ``ModelPrices`` needs ``RunOptions.model``."""

    def cost(self, usage: Usage, model: str | None, /) -> float: ...


@dataclass(frozen=True)
class RunOptions:
    """``model`` None = the provider's default; ``cost_fn(usage, model) -> USD`` or ``prices`` (a ``PriceTable``,
    e.g. the gateway's price table) prices each call, one of them is required by ``Limits.cost_cap_usd`` and
    giving both is a ``ValueError``. ``cost_fn`` gets the model the answer names (else ``model``); ``prices`` gets
    ``model`` when it is set (the name the caller asked for: a class gives its conservative bound), else the
    answer's model. A pricing failure after a call ends the run with ``RunStatus.ERROR`` (``reason`` says why,
    ``error`` is None; the answer stays in the history). ``clock`` returns seconds (monotonic); ``stream`` uses ``provider.stream``."""

    model: str | None = None
    limits: Limits = field(default_factory=Limits)
    tool_policy: ToolPolicy = field(default_factory=ToolPolicy)
    cost_fn: Callable[[Usage, str | None], float] | None = None
    clock: Callable[[], float] = time.monotonic
    stream: bool = False
    prices: PriceTable | None = None


@dataclass(frozen=True)
class ToolDecision:
    """One policy decision (an "ask" ends as ALLOW or DENY). A call whose arguments ``around_tool`` changed is
    checked again and recorded a second time."""

    call_id: str
    tool: str
    decision: Decision
    reason: str = ""


@dataclass(frozen=True)
class RunResult:
    """``text`` = the last assistant text; ``messages`` = the conversation as OpenAI-shape dicts; ``turns`` =
    model calls made; ``reason`` = why the run stopped; ``error`` = the ``ProviderError`` of status ERROR (None
    when pricing a call failed);
    ``estimated`` = some call sent no usage and its tokens were estimated (characters / 4)."""

    text: str
    status: RunStatus
    messages: list[dict[str, Any]]
    usage: Usage
    cost_usd: float
    turns: int
    tool_decisions: tuple[ToolDecision, ...]
    reason: str = ""
    error: ProviderError | None = None
    estimated: bool = False
