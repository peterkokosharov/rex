# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The small loop core: ``run(provider, messages, tools, hooks, options=...)`` asks the model, runs the tools it
calls and repeats until the model answers without tool calls or a limit stops the run.

- **Hooks** (``LoopHooks``, every one optional): ``before_model(step, messages)`` runs before each model call and
  may return a ``Stop``; ``around_tool(call, proceed)`` wraps each allowed tool call (``proceed(args=None)`` runs
  the tool, the hook returns a ``ToolResult``: log, change arguments, refuse, replace the result);
  ``on_usage(usage)`` gets the ``Usage`` of every model call; ``on_token(text)`` gets streamed text.
- **Limits** are checked before every model call (never in the middle of one): turns, input tokens, cost (with
  ``RunOptions.cost``, a callable ``(usage, model) -> USD``), wall time; per call: output tokens, tool timeout,
  result size, calls per tool, concurrency.
- **Tool policy** (``ToolPolicy``): enabled tools, per-tool call caps and timeouts, and ``decide(call, args)``,
  any callable that returns ``"allow"``, ``"ask"`` or ``"deny"`` (optionally with a reason). "ask" goes to
  ``ToolPolicy.ask(call, args) -> bool``; without one the call is denied. Every decision is in
  ``RunResult.tool_decisions``.
- The caller's ``messages`` are not changed. ``RunResult.messages`` holds them followed by the new messages as
  plain dicts in the OpenAI shape (an assistant message keeps the vendor fields the server sent).
- A ``ProviderError`` from the provider and an exception from a hook propagate; an exception inside a tool becomes
  a failed ``ToolResult`` the model sees.

Public sources: the OpenAI Chat Completions and Anthropic Messages tool-use documentation (tool call / tool
result turn shape, finish and stop reasons).
"""

from __future__ import annotations

import json
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .messages import ChatCompletionChunk, ChatMessage, ToolCall, Usage
from .providers.base import ChatRequest, Provider
from .providers.errors import ProviderError
from .tools.base import Tool, ToolResult
from .tools.registry import ToolRegistry

ALLOW, ASK, DENY = "allow", "ask", "deny"
_DECISIONS = frozenset({ALLOW, ASK, DENY})
_REFUSALS = frozenset({"content_filter", "refusal"})


class RunStatus(str, Enum):
    """Why a run ended."""

    COMPLETE = "complete"        # the model answered without tool calls
    MAX_TOKENS = "max_tokens"    # the model hit its output token limit
    TURN_LIMIT = "turn_limit"    # Limits.max_turns model calls made
    TOKEN_LIMIT = "token_limit"  # Limits.max_input_tokens used
    COST_LIMIT = "cost_limit"    # Limits.cost_cap_usd spent
    TIME_LIMIT = "time_limit"    # Limits.question_timeout passed
    REFUSED = "refused"          # the model or its server refused (content filter)
    STOPPED = "stopped"          # a before_model hook returned Stop()


@dataclass(frozen=True)
class Stop:
    """Returned by ``before_model`` to end the run (e.g. a cost cap kept outside the loop)."""

    status: RunStatus = RunStatus.STOPPED
    reason: str = ""


@dataclass(frozen=True)
class Limits:
    """Run limits; ``None`` means no limit. ``max_input_tokens`` counts the whole prompt of every call (input +
    cache reads + cache writes); timeouts are seconds."""

    max_turns: int | None = 50
    max_input_tokens: int | None = None
    max_output_tokens_per_call: int | None = None
    cost_cap_usd: float | None = None
    question_timeout: float | None = None
    tool_timeout: float | None = None
    max_tool_result_chars: int | None = None
    max_calls_per_tool: int | None = None
    max_concurrent_tools: int = 1


Decide = Callable[[ToolCall, dict[str, Any]], "str | tuple[str, str]"]


@dataclass(frozen=True)
class ToolPolicy:
    """Which tool calls run. ``enabled`` None = every tool given to ``run``; ``calls`` and ``timeout`` override
    ``Limits.max_calls_per_tool`` and ``Limits.tool_timeout`` per tool name; ``decide`` is the generic decision
    point (a role table, a rule engine, a prompt); ``ask`` answers "ask" decisions."""

    enabled: frozenset[str] | None = None
    calls: Mapping[str, int] = field(default_factory=dict)
    timeout: Mapping[str, float] = field(default_factory=dict)
    decide: Decide | None = None
    ask: Callable[[ToolCall, dict[str, Any]], bool] | None = None


@dataclass(frozen=True)
class LoopHooks:
    """Optional callbacks; see the module docstring."""

    before_model: Callable[[int, list[Any]], Stop | None] | None = None
    around_tool: Callable[[ToolCall, Callable[..., ToolResult]], ToolResult] | None = None
    on_usage: Callable[[Usage], None] | None = None
    on_token: Callable[[str], None] | None = None


@dataclass(frozen=True)
class RunOptions:
    """``model`` None = the provider's default; ``cost(usage, model) -> USD`` prices each call (needed for
    ``Limits.cost_cap_usd``); ``clock`` returns seconds (monotonic); ``stream`` uses ``provider.stream``."""

    model: str | None = None
    limits: Limits = field(default_factory=Limits)
    tool_policy: ToolPolicy = field(default_factory=ToolPolicy)
    cost: Callable[[Usage, str | None], float] | None = None
    clock: Callable[[], float] = time.monotonic
    stream: bool = False


@dataclass(frozen=True)
class ToolDecision:
    """One policy decision: ``decision`` is "allow" or "deny" (an "ask" ends as one of them)."""

    call_id: str
    tool: str
    decision: str
    reason: str = ""


@dataclass(frozen=True)
class RunResult:
    """``text`` = the last assistant text; ``turns`` = model calls made; ``reason`` = why a hook stopped."""

    text: str
    status: RunStatus
    messages: list[Any]
    usage: Usage
    cost_usd: float
    turns: int
    tool_decisions: tuple[ToolDecision, ...]
    reason: str = ""


_DEFAULT_OPTIONS = RunOptions()


def run(provider: Provider, messages: Sequence[ChatMessage | Mapping[str, Any]],
        tools: ToolRegistry | Iterable[Tool] | None = None, hooks: LoopHooks | None = None, *,
        options: RunOptions | None = None) -> RunResult:
    """Run the model with tools until it answers or a limit stops it. ``tools`` is a ``ToolRegistry`` or any
    iterable of ``Tool`` objects; ``options`` None means ``RunOptions()``."""
    state = _Run(provider, messages, _tool_table(tools), hooks or LoopHooks(), options or _DEFAULT_OPTIONS)
    while True:
        stop = state.check_limits()
        if stop is None and state.hooks.before_model is not None:
            stop = state.hooks.before_model(state.turns, state.messages)
        if stop is not None:
            return state.result(stop.status, stop.reason)
        message, finish = state.call_model()
        state.messages.append(message)
        if finish == "length":
            return state.result(RunStatus.MAX_TOKENS)
        if finish in _REFUSALS:
            return state.result(RunStatus.REFUSED)
        if not message.get("tool_calls"):
            return state.result(RunStatus.COMPLETE)
        state.run_tools(message["tool_calls"])


def _tool_table(tools: ToolRegistry | Iterable[Tool] | None) -> dict[str, Tool]:
    if tools is None:
        return {}
    if isinstance(tools, ToolRegistry):
        found = (tools.get(name) for name in tools.list_tools())
        return {t.name: t for t in found if t is not None}
    return {t.name: t for t in tools}


class _Run:
    """Mutable state of one ``run`` call."""

    def __init__(self, provider: Provider, messages: Sequence[Any], tools: dict[str, Tool], hooks: LoopHooks,
                 options: RunOptions) -> None:
        self.provider, self.tools, self.hooks, self.options = provider, tools, hooks, options
        self.limits, self.policy = options.limits, options.tool_policy
        self.messages: list[Any] = list(messages)
        self.usage = Usage()
        self.cost = 0.0
        self.turns = 0
        self.decisions: list[ToolDecision] = []
        self.calls_made: Counter[str] = Counter()
        self.started = options.clock()

    def check_limits(self) -> Stop | None:
        lim, used = self.limits, self.usage
        prompt = used.input_tokens + used.cache_read_tokens + used.cache_write_tokens
        if lim.max_turns is not None and self.turns >= lim.max_turns:
            return Stop(RunStatus.TURN_LIMIT, f"{self.turns} model calls")
        if lim.max_input_tokens is not None and prompt >= lim.max_input_tokens:
            return Stop(RunStatus.TOKEN_LIMIT, f"{prompt} input tokens")
        if lim.cost_cap_usd is not None and self.cost >= lim.cost_cap_usd:
            return Stop(RunStatus.COST_LIMIT, f"{self.cost:.6f} USD spent")
        elapsed = self.options.clock() - self.started
        if lim.question_timeout is not None and elapsed >= lim.question_timeout:
            return Stop(RunStatus.TIME_LIMIT, f"{elapsed:.1f} s")
        return None

    def result(self, status: RunStatus, reason: str = "") -> RunResult:
        text = ""
        for msg in reversed(self.messages):
            role = msg.get("role") if isinstance(msg, Mapping) else getattr(msg, "role", None)
            if role == "assistant":
                content = msg.get("content") if isinstance(msg, Mapping) else msg.content
                text = content if isinstance(content, str) else ""
                break
        return RunResult(text=text, status=status, messages=self.messages, usage=self.usage, cost_usd=self.cost,
                         turns=self.turns, tool_decisions=tuple(self.decisions), reason=reason)

    def call_model(self) -> tuple[dict[str, Any], str | None]:
        """One model call: the assistant message as a dict and the finish reason; usage and cost counted."""
        schemas = [t.to_openai() for name, t in self.tools.items() if self._enabled(name)]
        request = ChatRequest(messages=list(self.messages), model=self.options.model, tools=schemas or None,
                              max_tokens=self.limits.max_output_tokens_per_call)
        self.turns += 1
        if self.options.stream:
            message, finish, usage, model = fold_stream(self.provider.stream(request), self.hooks.on_token)
        else:
            completion = self.provider.complete(request)
            choice = completion.choices[0] if completion.choices else {}
            raw = choice.get("message")
            message = {"role": "assistant", **(raw if isinstance(raw, Mapping) else {})}
            finish, usage, model = choice.get("finish_reason"), completion.token_usage, completion.model
        if usage is not None:
            self._count(usage, model or self.options.model)
        return message, finish

    def _count(self, usage: Usage, model: str | None) -> None:
        u = self.usage
        self.usage = Usage(u.input_tokens + usage.input_tokens, u.output_tokens + usage.output_tokens,
                           u.cache_read_tokens + usage.cache_read_tokens,
                           u.cache_write_tokens + usage.cache_write_tokens)
        if self.options.cost is not None:
            self.cost += float(self.options.cost(usage, model))
        if self.hooks.on_usage is not None:
            self.hooks.on_usage(usage)

    def _enabled(self, name: str) -> bool:
        return self.policy.enabled is None or name in self.policy.enabled

    def run_tools(self, raw_calls: Sequence[Mapping[str, Any]]) -> None:
        """Decide every call in order (a decision may ask a person), then run the allowed ones (concurrently up to
        ``Limits.max_concurrent_tools``) and append one tool message per call, in call order."""
        jobs = [self._prepare(ToolCall.from_dict(dict(raw))) for raw in raw_calls]
        workers = max(1, min(self.limits.max_concurrent_tools, len(jobs)))
        if workers == 1:
            results = [job() for job in jobs]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(lambda job: job(), jobs))
        for raw, result in zip(raw_calls, results):
            content = format_result(result, self.limits.max_tool_result_chars)
            self.messages.append({"role": "tool", "tool_call_id": raw.get("id") or "", "content": content})

    def _prepare(self, call: ToolCall) -> Callable[[], ToolResult]:
        """The policy decision for one call (recorded) and a job that returns its ``ToolResult``."""
        name = str(call.function.get("name") or "")
        args, error = parse_arguments(call.function.get("arguments"))
        decision, reason = (DENY, error) if error else self._decide(call, name, args)
        self.decisions.append(ToolDecision(call.id, name, decision, reason))
        if decision != ALLOW:
            return lambda: ToolResult(tool_name=name, success=False, error=f"denied: {reason}")
        self.calls_made[name] += 1
        tool = self.tools[name]
        timeout = self.policy.timeout.get(name, self.limits.tool_timeout)

        def proceed(new_args: dict[str, Any] | None = None) -> ToolResult:
            return execute_tool(tool, args if new_args is None else new_args, timeout)

        around = self.hooks.around_tool
        return proceed if around is None else (lambda: around(call, proceed))

    def _decide(self, call: ToolCall, name: str, args: dict[str, Any]) -> tuple[str, str]:
        if name not in self.tools:
            return DENY, f"unknown tool {name!r}"
        if not self._enabled(name):
            return DENY, f"tool {name!r} is not enabled"
        cap = self.policy.calls.get(name, self.limits.max_calls_per_tool)
        if cap is not None and self.calls_made[name] >= cap:
            return DENY, f"call limit of {name!r} reached ({cap})"
        if self.policy.decide is None:
            return ALLOW, ""
        decision, reason = _decision(self.policy.decide(call, args))
        if decision == ASK:
            if self.policy.ask is None:
                return DENY, reason or "needs approval and no one can be asked"
            return (ALLOW, reason) if self.policy.ask(call, args) else (DENY, reason or "refused when asked")
        return decision, reason


def _decision(value: str | tuple[str, str]) -> tuple[str, str]:
    decision, reason = (value, "") if isinstance(value, str) else (value[0], str(value[1]))
    if decision not in _DECISIONS:
        raise ValueError(f"ToolPolicy.decide returned {decision!r}; expected 'allow', 'ask' or 'deny'")
    return decision, reason


def parse_arguments(raw: Any) -> tuple[dict[str, Any], str]:
    """Tool call arguments (a JSON object string, a dict or empty) as a dict, or ``({}, error)``."""
    if raw is None or raw == "":
        return {}, ""
    if isinstance(raw, Mapping):
        return dict(raw), ""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        return {}, f"arguments are not valid JSON ({exc})"
    if not isinstance(value, dict):
        return {}, "arguments are not a JSON object"
    return value, ""


def execute_tool(tool: Tool, args: dict[str, Any], timeout: float | None = None) -> ToolResult:
    """Run ``tool.execute(**args)``; an exception or a timeout gives a failed result. On a timeout the worker
    thread is left to finish on its own (a Python thread cannot be killed); it is a daemon thread."""
    if timeout is None:
        return _call_tool(tool, args)
    box: list[ToolResult] = []
    worker = threading.Thread(target=lambda: box.append(_call_tool(tool, args)), daemon=True,
                              name=f"rexlib-tool-{tool.name}")
    worker.start()
    worker.join(timeout)
    return box[0] if box else ToolResult(tool_name=tool.name, success=False, error=f"timed out after {timeout} s")


def _call_tool(tool: Tool, args: dict[str, Any]) -> ToolResult:
    try:
        value = tool.execute(**args)
    except Exception as exc:  # the model sees the failure; the run goes on
        return ToolResult(tool_name=tool.name, success=False, error=f"{type(exc).__name__}: {exc}")
    return value if isinstance(value, ToolResult) else ToolResult(tool_name=tool.name, success=True, result=value)


def format_result(result: ToolResult, limit: int | None = None) -> str:
    """The tool message text: the result (JSON unless a string) or ``Error: ...``, cut to ``limit`` chars."""
    if not result.success:
        text = f"Error: {result.error or 'tool failed'}"
    elif result.result is None:
        text = ""
    elif isinstance(result.result, str):
        text = result.result
    else:
        text = json.dumps(result.result, ensure_ascii=False, default=str)
    if limit is not None and len(text) > limit:
        text = f"{text[:limit]}\n[truncated {len(text) - limit} chars]"
    return text


def fold_stream(chunks: Iterable[ChatCompletionChunk], on_token: Callable[[str], None] | None = None
                ) -> tuple[dict[str, Any], str | None, Usage | None, str]:
    """Fold streamed chunks into (assistant message dict, finish reason, usage, model). Tool call deltas are
    joined by ``index`` (arguments concatenated, other keys such as vendor signatures kept)."""
    text: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    finish, usage, model = None, None, ""
    for chunk in chunks:
        if chunk.error and not chunk.choices:
            raise ProviderError(f"error in the stream: {chunk.error}", kind=ProviderError.BAD_RESPONSE)
        model = chunk.model or model
        if chunk.content:
            text.append(chunk.content)
            if on_token is not None:
                on_token(chunk.content)
        for position, delta in enumerate(chunk.delta.get("tool_calls") or ()):
            _merge_call(calls, delta, position)
        finish = chunk.finish_reason or finish
        usage = chunk.token_usage or usage
    message: dict[str, Any] = {"role": "assistant", "content": "".join(text) if text else None}
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return message, finish, usage, model


def _merge_call(calls: dict[int, dict[str, Any]], delta: Mapping[str, Any], position: int) -> None:
    index = delta.get("index")
    entry = calls.setdefault(index if isinstance(index, int) else position,
                             {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    for key, value in delta.items():
        if key == "function" and isinstance(value, Mapping):
            fn = entry["function"]
            fn["name"] = fn["name"] or str(value.get("name") or "")
            fn["arguments"] += str(value.get("arguments") or "")
        elif key not in ("index", "function") and value:
            entry[key] = value
