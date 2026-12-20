# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``run()``: model call, tool calls, repeat; see ``rexlib.loop`` for the contract."""

from __future__ import annotations

import copy
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

from ..messages import ChatCompletionChunk, ChatMessage, Usage
from ..providers.base import ChatRequest, Provider
from ..providers.errors import ProviderError
from ..tools.base import Tool
from ..tools.registry import ToolRegistry
from .calls import ToolRunner, unique_calls
from .options import LoopHooks, RunOptions, RunResult, RunStatus, Stop
from .stream import estimate_usage, fold_stream, stream_error

_REFUSALS = frozenset({"content_filter", "refusal"})
_DEFAULT_OPTIONS = RunOptions()


class _ProviderFailed(Exception):
    """A ``ProviderError`` raised by the provider (not by a hook), carried up to ``run``."""

    def __init__(self, error: ProviderError) -> None:
        super().__init__(str(error))
        self.error = error


class _PricingFailed(Exception):
    """Pricing a finished call failed (``cost_fn`` or ``prices`` raised); ``message`` is the answer received."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.message: dict[str, Any] = {}


def run(provider: Provider, messages: Sequence[ChatMessage | Mapping[str, Any]],
        tools: ToolRegistry | Iterable[Tool] | None = None, hooks: LoopHooks | None = None, *,
        options: RunOptions | None = None) -> RunResult:
    """Run the model with tools until it answers or a limit stops it. ``tools`` is a ``ToolRegistry`` or any
    iterable of ``Tool`` objects; ``options`` None means ``RunOptions()``."""
    options = options or _DEFAULT_OPTIONS
    if options.cost_fn is not None and options.prices is not None:
        raise ValueError("give RunOptions.cost_fn or RunOptions.prices, not both")
    if options.limits.cost_cap_usd is not None and options.cost_fn is None and options.prices is None:
        raise ValueError("Limits.cost_cap_usd needs RunOptions.cost_fn (a callable (usage, model) -> USD) or "
                         "RunOptions.prices (a price table)")
    _check_prices(options)
    state = _Run(provider, messages, _tool_table(tools), hooks or LoopHooks(), options)
    while True:
        stop = state.check_limits()
        if stop is None and state.hooks.before_model is not None:
            stop = state.hooks.before_model(state.turns, state.messages)
        if stop is not None:
            return state.result(stop.status, stop.reason)
        try:
            message, finish = state.call_model()
        except _ProviderFailed as failed:
            return state.result(RunStatus.ERROR, str(failed.error), failed.error)
        except _PricingFailed as failed:  # the answer is kept, its unanswered tool calls dropped (valid history)
            failed.message.pop("tool_calls", None)
            state.messages.append(failed.message)
            return state.result(RunStatus.ERROR, failed.reason)
        if finish == "length":  # unfinished tool calls are dropped: the history stays valid
            message.pop("tool_calls", None)
        elif message.get("tool_calls"):
            message["tool_calls"] = unique_calls(message["tool_calls"], state.turns)
        state.messages.append(message)
        if finish == "length":
            return state.result(RunStatus.MAX_TOKENS)
        if finish in _REFUSALS:
            return state.result(RunStatus.REFUSED)
        if not message.get("tool_calls"):
            return state.result(RunStatus.COMPLETE)
        state.messages.extend(state.runner.run_all(message["tool_calls"]))


def _check_prices(options: RunOptions) -> None:
    """``RunOptions.prices`` must price ``RunOptions.model`` before any call is made: a zero ``Usage`` is priced
    once (a ``ModelPrices`` without ``model``, or an unknown or unpriced name, fails here, not after a paid call)."""
    if options.prices is None:
        return
    try:
        options.prices.cost(Usage(), options.model)
    except Exception as exc:
        raise ValueError(f"RunOptions.prices cannot price RunOptions.model={options.model!r} ({exc}); for a "
                         "gateway target use prices.for_target(target)") from exc


def _tool_table(tools: ToolRegistry | Iterable[Tool] | None) -> dict[str, Tool]:
    if tools is None:
        return {}
    if isinstance(tools, ToolRegistry):
        found = (tools.get(name) for name in tools.list_tools())
        return {t.name: t for t in found if t is not None}
    return {t.name: t for t in tools}


def _as_dict(message: ChatMessage | Mapping[str, Any]) -> dict[str, Any]:
    return message.to_dict() if isinstance(message, ChatMessage) else copy.deepcopy(dict(message))


def _provider_chunks(stream: Iterable[ChatCompletionChunk]) -> Iterator[ChatCompletionChunk]:
    """The provider's chunks; its failures (raised or sent as error chunks) become ``_ProviderFailed``."""
    iterator = iter(stream)
    while True:
        try:
            chunk = next(iterator)
        except StopIteration:
            return
        except ProviderError as exc:
            raise _ProviderFailed(exc) from exc
        error = stream_error(chunk)
        if error is not None:
            raise _ProviderFailed(error)
        yield chunk


class _Run:
    """Mutable state of one ``run`` call."""

    def __init__(self, provider: Provider, messages: Sequence[ChatMessage | Mapping[str, Any]],
                 tools: dict[str, Tool], hooks: LoopHooks, options: RunOptions) -> None:
        self.provider, self.hooks, self.options, self.limits = provider, hooks, options, options.limits
        self.messages: list[dict[str, Any]] = [_as_dict(m) for m in messages]
        self.usage = Usage()
        self.cost = 0.0
        self.turns = 0
        self.estimated = False
        self.started = options.clock()
        self.runner = ToolRunner(tools, options, hooks, self.time_left)

    def time_left(self) -> float | None:
        if self.limits.run_timeout is None:
            return None
        return self.limits.run_timeout - (self.options.clock() - self.started)

    def check_limits(self) -> Stop | None:
        lim, used = self.limits, self.usage
        prompt = used.input_tokens + used.cache_read_tokens + used.cache_write_tokens
        if lim.max_turns is not None and self.turns >= lim.max_turns:
            return Stop(RunStatus.TURN_LIMIT, f"{self.turns} model calls")
        if lim.max_input_tokens is not None and prompt >= lim.max_input_tokens:
            return Stop(RunStatus.TOKEN_LIMIT, f"{prompt} input tokens")
        if lim.cost_cap_usd is not None and self.cost >= lim.cost_cap_usd:
            return Stop(RunStatus.COST_LIMIT, f"{self.cost:.6f} USD spent")
        left = self.time_left()
        if left is not None and left <= 0:
            return Stop(RunStatus.TIME_LIMIT, f"run_timeout of {lim.run_timeout:g} s passed")
        return None

    def result(self, status: RunStatus, reason: str = "", error: ProviderError | None = None) -> RunResult:
        last: dict[str, Any] = next((m for m in reversed(self.messages) if m.get("role") == "assistant"), {})
        content = last.get("content")
        return RunResult(text=content if isinstance(content, str) else "", status=status, messages=self.messages,
                         usage=self.usage, cost_usd=self.cost, turns=self.turns,
                         tool_decisions=tuple(self.runner.decisions), reason=reason, error=error,
                         estimated=self.estimated)

    def call_model(self) -> tuple[dict[str, Any], str | None]:
        """One model call: the assistant message as a dict and the finish reason; usage (estimated when the
        provider sent none) and cost counted."""
        request = ChatRequest(messages=list(self.messages), model=self.options.model,
                              tools=self.runner.schemas() or None, max_tokens=self.limits.max_output_tokens_per_call)
        self.turns += 1
        message, finish, usage, model = self._streamed(request) if self.options.stream else self._completed(request)
        if usage is None:
            usage, self.estimated = estimate_usage(self.messages, message), True
        try:
            self._count(usage, model or None)
        except _PricingFailed as failed:
            failed.message = message
            raise
        return message, finish

    def _completed(self, request: ChatRequest) -> tuple[dict[str, Any], str | None, Usage | None, str]:
        try:
            completion = self.provider.complete(request)
            if not completion.choices:
                raise ProviderError("the answer has no choices", kind=ProviderError.BAD_RESPONSE)
        except ProviderError as exc:
            raise _ProviderFailed(exc) from exc
        choice = completion.choices[0]
        raw = choice.get("message")
        message = {"role": "assistant", **copy.deepcopy(raw if isinstance(raw, Mapping) else {})}
        return message, choice.get("finish_reason"), completion.token_usage, completion.model

    def _streamed(self, request: ChatRequest) -> tuple[dict[str, Any], str | None, Usage | None, str]:
        try:
            stream = self.provider.stream(request)
        except ProviderError as exc:
            raise _ProviderFailed(exc) from exc
        close = getattr(stream, "close", None)
        seen: list[str] = []

        def on_token(text: str) -> None:
            seen.append(text)
            if self.hooks.on_token is not None:
                self.hooks.on_token(text)

        try:
            return fold_stream(_provider_chunks(stream), on_token)
        except _ProviderFailed as failed:
            self._count_broken(failed.error, "".join(seen))
            raise
        finally:  # an abandoned stream releases its connection
            if callable(close):
                close()

    def _count_broken(self, error: ProviderError, partial: str) -> None:
        """Count a stream that broke after output: the usage the error carries (a gateway's
        ``StreamInterrupted`` says what it charged), else an estimate from the partial text; nothing when no text
        came (a failure before output costs nothing). A pricing failure here is ignored: the run already ends with
        the provider error."""
        usage = getattr(error, "usage", None)
        if isinstance(usage, Usage):
            estimated = bool(getattr(error, "estimated", False))
        elif partial:
            usage, estimated = estimate_usage(self.messages, {"content": partial}), True
        else:
            return
        self.estimated = self.estimated or estimated
        try:
            self._count(usage, None)
        except _PricingFailed:
            pass

    def _count(self, usage: Usage, answered: str | None) -> None:
        """Add the call's usage and cost; ``answered`` = the model the answer names (may be empty)."""
        u = self.usage
        self.usage = Usage(u.input_tokens + usage.input_tokens, u.output_tokens + usage.output_tokens,
                           u.cache_read_tokens + usage.cache_read_tokens,
                           u.cache_write_tokens + usage.cache_write_tokens)
        if self.hooks.on_usage is not None:
            self.hooks.on_usage(usage)
        asked, options = self.options.model, self.options
        try:
            if options.cost_fn is not None:
                self.cost += float(options.cost_fn(usage, answered or asked))
            elif options.prices is not None:
                self.cost += float(options.prices.cost(usage, asked or answered))
        except Exception as exc:  # a pricing failure ends the run as an error result, never escapes run()
            raise _PricingFailed(f"pricing the call failed ({type(exc).__name__}: {exc})") from exc
