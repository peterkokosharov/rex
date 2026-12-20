# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""One tool-mode request (``run_tool_turn``): run the CLI, read the reply, and at most one more attempt, either a
retry after a protocol error or a nudge after prose that refuses, announces or garbles a tool call."""

from __future__ import annotations

import re
import time
from typing import Any

from .errors import GatewayError, ProtocolError
from .prompt import retry_prompt
from .reply import interpret_reply, looks_like_attempted_call
from .request import ToolSpec

MIN_RETRY_SECONDS = 10.0

NUDGE = "Reply with only the JSON tool envelope if a tool is needed."

# A prose reply that refuses a tool or merely announces one. Deliberately narrow: ordinary answers
# that mention tools in passing are never retried.
_REFUSAL_RE = re.compile(
    r"no such tool"
    r"|tool[^.]{0,40}(?:not available|unavailable|isn't available)"
    r"|(?:don't|do not|doesn't|cannot|can't|unable to)[^.]{0,40}\b(?:access|use|call|run|invoke)\b[^.]{0,30}\btools?\b"
    r"|^\s*(?:i(?:'ll| will| am going to|'m going to)|let me)\s+(?:use|run|call|execute|invoke)\b[^.]{0,60}\b(?:tool|bash|command)",
    re.IGNORECASE)
_TURN_OPTIONS = frozenset({"run_kw", "stats", "clock"})
_UNREADABLE = "reason=unreadable tool call"
_PROTOCOL_ERROR = "tool_protocol_error"


def looks_like_tool_refusal(text: str) -> bool:
    """True for prose that refuses to use a tool or only announces that it will."""
    return bool(_REFUSAL_RE.search(text[:600]))


def wants_nudge(text: str) -> bool:
    """Prose that refuses or announces a tool, wraps an envelope or holds native call markup that
    did not parse as a call: worth one nudge."""
    return looks_like_tool_refusal(text) or looks_like_attempted_call(text)


def sum_usage(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Add up the numeric CLI usage counters of two attempts."""
    out = dict(a or {})
    for key, value in (b or {}).items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            old = out.get(key, 0)
            out[key] = (old if isinstance(old, (int, float)) and not isinstance(old, bool) else 0) + value
    return out


def run_tool_turn(runner: Any, prompt: str, model: str, claude_bin: Any, timeout: float, spec: ToolSpec,
                  **options: Any) -> dict[str, Any]:
    """One tool-mode request: run the CLI, then parse and validate its reply; retry at most once.

    One deadline (``timeout`` seconds) covers both attempts: the retry gets only the time left and
    is skipped with 504 when less than MIN_RETRY_SECONDS remain. A second bad reply gives 502
    tool_protocol_error; nothing half-valid is passed on. Prose under tool_choice auto is a valid
    first answer and is never retried. Options: ``run_kw`` goes to the runner (system_prompt,
    json_schema), ``stats`` is the dict to fill, ``clock`` replaces time.monotonic (tests).
    Returns ``stats`` updated with {"content", "calls", "usage", "retries"}.
    """
    unknown = sorted(set(options) - _TURN_OPTIONS)
    if unknown:
        raise TypeError(f"run_tool_turn() got an unexpected keyword argument '{unknown[0]}'")
    turn = _Turn(runner, (model, claude_bin), spec, options)
    return turn.run(prompt, timeout)


class _Turn:
    """The state of one run_tool_turn call: runner, target (model, binary), spec, stats and the deadline."""

    def __init__(self, runner: Any, target: tuple[str, Any], spec: ToolSpec, options: dict[str, Any]) -> None:
        self.runner = runner
        self.model, self.claude_bin = target
        self.spec = spec
        self.run_kw = options.get("run_kw") or {}
        stats = options.get("stats")
        self.stats: dict[str, Any] = {} if stats is None else stats
        self.clock = options.get("clock", time.monotonic)
        self.deadline = 0.0

    def _call(self, prompt: str, budget: float) -> dict[str, Any]:
        result = self.runner(prompt, self.model, self.claude_bin, budget, **self.run_kw)
        self.stats["usage"] = sum_usage(self.stats["usage"], result.get("usage") or {})
        return result

    def run(self, prompt: str, timeout: float) -> dict[str, Any]:
        stats = self.stats
        stats.update(retries=0, calls=[], usage={})
        self.deadline = self.clock() + timeout
        attempt_prompt, budget = prompt, timeout
        for attempt in (1, 2):
            result = self._call(attempt_prompt, budget)
            info: dict[str, Any] = {}
            try:
                content, calls = interpret_reply(result, self.spec, info)
            except ProtocolError as exc:
                reason = str(exc)
            else:
                stats.update(content=content, calls=calls, form=info.get("form"))
                prose = not calls and self.spec.choice == "auto" and bool(content) and info.get("form") == "text"
                return self._after_prose(prompt, attempt, content) if prose else stats
            if attempt == 2:
                break
            budget = self.deadline - self.clock()
            if budget < MIN_RETRY_SECONDS:
                raise GatewayError(504, f"the model broke the tool protocol ({reason}) and too little time is "
                                   "left to retry", "timeout", f"reason={reason}")
            stats["retries"] = 1
            attempt_prompt = retry_prompt(prompt, reason)
        raise GatewayError(502, f"the model broke the tool protocol twice: {reason}", _PROTOCOL_ERROR,
                           f"reason={reason}")

    def _after_prose(self, prompt: str, attempt: int, content: str) -> dict[str, Any]:
        """A prose answer under tool_choice auto: kept, nudged once, or refused when it is a garbled call."""
        if attempt == 2 and looks_like_attempted_call(content):
            # the retry after a protocol error is again a broken call: never pass it on as an answer
            raise GatewayError(502, "the model wrote a tool call that could not be read, also after one "
                               "retry; nothing was run", _PROTOCOL_ERROR, _UNREADABLE)
        if attempt != 1 or not wants_nudge(content):
            return self.stats
        attempted = looks_like_attempted_call(content)
        if attempted and self.deadline - self.clock() < MIN_RETRY_SECONDS:
            raise GatewayError(504, "the model wrote a tool call that could not be read and too little "
                               "time is left to ask again; nothing was run", "timeout", _UNREADABLE)
        nudged = self._nudge_once(prompt, self.deadline - self.clock())
        if nudged is not None:
            return nudged
        if attempted:  # never hand a broken call back as a normal final answer
            raise GatewayError(502, "the model wrote a tool call that could not be read, also after "
                               "one reminder; nothing was run", _PROTOCOL_ERROR, _UNREADABLE)
        return self.stats

    def _nudge_once(self, prompt: str, budget: float) -> dict[str, Any] | None:
        """One retry with a short nudge after a prose refusal; None keeps the first (prose) answer."""
        if budget < MIN_RETRY_SECONDS:
            return None
        try:
            result = self._call(prompt + "\n\n[Gateway note]\n" + NUDGE, budget)
        except GatewayError:
            return None  # the first prose answer is valid; a failed retry must not turn it into an error
        self.stats["retries"] = 1
        info: dict[str, Any] = {}
        try:
            content, calls = interpret_reply(result, self.spec, info)
        except ProtocolError:
            return None
        if not calls:
            return None
        self.stats.update(content=content, calls=calls, form=info.get("form"))
        return self.stats
