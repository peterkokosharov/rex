# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Tool calls of one model answer: ids, policy decisions, ``around_tool``, timeouts and the tool messages."""

from __future__ import annotations

import copy
import json
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..messages import ToolCall
from ..tools.base import Tool, ToolResult
from .options import Decision, LoopHooks, RunOptions, ToolDecision

Job = Callable[[], ToolResult]


def unique_calls(raw_calls: Sequence[Mapping[str, Any]], turn: int) -> list[dict[str, Any]]:
    """Copies of ``raw_calls`` where every call has an id, unique within the answer (a missing id becomes
    ``call_<turn>_<position>``; a repeated one gets ``_2``, ``_3`` ...)."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_calls):
        call = copy.deepcopy(dict(raw))
        base = str(call.get("id") or f"call_{turn}_{position}")
        call_id, n = base, 2
        while call_id in seen:
            call_id, n = f"{base}_{n}", n + 1
        seen.add(call_id)
        call["id"] = call_id
        out.append(call)
    return out


def parse_arguments(raw: Any) -> tuple[dict[str, Any], str]:
    """Tool call arguments (a JSON object string, a dict or empty) as a dict, or ``({}, error)``."""
    if raw is None or raw == "":
        return {}, ""
    if isinstance(raw, Mapping):
        return copy.deepcopy(dict(raw)), ""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        return {}, f"arguments are not valid JSON ({exc})"
    if not isinstance(value, dict):
        return {}, "arguments are not a JSON object"
    return value, ""


def execute_tool(tool: Tool, args: dict[str, Any], timeout: float | None = None) -> ToolResult:
    """Run ``tool.execute(**args)``; an exception or a timeout gives a failed result.

    With a timeout the tool runs in a daemon thread. A Python thread cannot be killed, so a timed-out tool keeps
    running until it returns and its result is dropped: tools given a timeout must be safe to abandon (no lock
    held forever, no half-written file that matters). Any exception in that thread, ``BaseException`` included,
    is reported as itself, never as a timeout."""
    if timeout is None:
        return _call_tool(tool, args)
    box: list[ToolResult] = []

    def work() -> None:
        try:
            box.append(_call_tool(tool, args))
        except BaseException as exc:  # e.g. SystemExit inside a worker thread: report it, do not hide it
            box.append(ToolResult(tool_name=tool.name, success=False, error=f"{type(exc).__name__}: {exc}"))

    worker = threading.Thread(target=work, daemon=True, name=f"rexlib-tool-{tool.name}")
    worker.start()
    worker.join(max(timeout, 0.0))
    return box[0] if box else ToolResult(tool_name=tool.name, success=False,
                                         error=f"timed out after {max(timeout, 0.0):g} s")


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


def _copy_call(call: ToolCall) -> ToolCall:
    return ToolCall(id=call.id, type=call.type, function=copy.deepcopy(call.function), index=call.index)


def _as_decision(value: Any) -> tuple[Decision, str]:
    raw, reason = (value[0], str(value[1])) if isinstance(value, tuple) else (value, "")
    try:
        return Decision(raw), reason
    except ValueError:
        raise ValueError(f"ToolPolicy.decide returned {raw!r}; expected 'allow', 'ask' or 'deny'") from None


def _refused(name: str, reason: str) -> ToolResult:
    return ToolResult(tool_name=name, success=False, error=f"denied: {reason}")


class ToolRunner:
    """Policy, call counts and decisions of one run; ``run_all`` answers the tool calls of one model answer."""

    def __init__(self, tools: dict[str, Tool], options: RunOptions, hooks: LoopHooks,
                 time_left: Callable[[], float | None]) -> None:
        self.tools, self.hooks, self.time_left = tools, hooks, time_left
        self.policy, self.limits = options.tool_policy, options.limits
        self.decisions: list[ToolDecision] = []
        self.calls_made: Counter[str] = Counter()
        self._lock = threading.Lock()

    def enabled(self, name: str) -> bool:
        return self.policy.enabled is None or name in self.policy.enabled

    def schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai() for name, t in self.tools.items() if self.enabled(name)]

    def run_all(self, calls: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Decide every call in order (a decision may ask a person), run the allowed ones (concurrently up to
        ``Limits.max_concurrent_tools``) and return one tool message per call, in call order."""
        jobs = [self._prepare(ToolCall.from_dict(dict(c))) for c in calls]
        workers = max(1, min(self.limits.max_concurrent_tools, len(jobs)))
        if workers == 1:
            results = [job() for job in jobs]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(lambda job: job(), jobs))
        return [{"role": "tool", "tool_call_id": c["id"],
                 "content": format_result(r, self.limits.max_tool_result_chars)} for c, r in zip(calls, results)]

    def _record(self, call_id: str, name: str, decision: Decision, reason: str) -> None:
        with self._lock:
            self.decisions.append(ToolDecision(call_id, name, decision, reason))

    def _prepare(self, call: ToolCall) -> Job:
        name = str(call.function.get("name") or "")
        args, error = parse_arguments(call.function.get("arguments"))
        decision, reason = (Decision.DENY, error) if error else self._gate(call, name, args)
        self._record(call.id, name, decision, reason)
        if decision != Decision.ALLOW:
            return lambda: _refused(name, reason)
        self.calls_made[name] += 1
        return self._job(call, self.tools[name], args)

    def _gate(self, call: ToolCall, name: str, args: dict[str, Any]) -> tuple[Decision, str]:
        if name not in self.tools:
            return Decision.DENY, f"unknown tool {name!r}"
        if not self.enabled(name):
            return Decision.DENY, f"tool {name!r} is not enabled"
        cap = self.policy.max_calls.get(name, self.limits.max_calls_per_tool)
        if cap is not None and self.calls_made[name] >= cap:
            return Decision.DENY, f"call limit of {name!r} reached ({cap})"
        return self._policy(call, args)

    def _policy(self, call: ToolCall, args: dict[str, Any]) -> tuple[Decision, str]:
        """``decide`` and ``ask`` only; both get copies."""
        if self.policy.decide is None:
            return Decision.ALLOW, ""
        decision, reason = _as_decision(self.policy.decide(_copy_call(call), copy.deepcopy(args)))
        if decision != Decision.ASK:
            return decision, reason
        if self.policy.ask is None:
            return Decision.DENY, reason or "needs approval and no one can be asked"
        if self.policy.ask(_copy_call(call), copy.deepcopy(args)):
            return Decision.ALLOW, reason
        return Decision.DENY, reason or "refused when asked"

    def _timeout(self, name: str) -> float | None:
        timeout = self.policy.timeouts.get(name, self.limits.tool_timeout)
        left = self.time_left()
        return timeout if left is None else (left if timeout is None else min(timeout, left))

    def _job(self, call: ToolCall, tool: Tool, args: dict[str, Any]) -> Job:
        used: list[bool] = []

        def proceed(new_args: Mapping[str, Any] | None = None) -> ToolResult:
            if used:
                raise RuntimeError("proceed() may be called only once per tool call")
            used.append(True)
            run_args = args
            if new_args is not None:
                if not isinstance(new_args, Mapping):
                    raise TypeError(f"proceed() takes a dict of arguments, not {type(new_args).__name__}")
                run_args = copy.deepcopy(dict(new_args))
                if run_args != args:  # changed arguments are decided again
                    decision, reason = self._policy(call, run_args)
                    self._record(call.id, tool.name, decision, f"changed arguments {reason}".strip())
                    if decision != Decision.ALLOW:
                        return _refused(tool.name, reason or "changed arguments refused")
            return execute_tool(tool, run_args, self._timeout(tool.name))

        around = self.hooks.around_tool
        if around is None:
            return proceed

        def wrapped() -> ToolResult:
            result = around(_copy_call(call), proceed)
            if not isinstance(result, ToolResult):
                raise TypeError(f"LoopHooks.around_tool returned {type(result).__name__}, expected ToolResult")
            return result

        return wrapped
