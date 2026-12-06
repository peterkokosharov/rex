# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The small loop core: ``run(provider, messages, tools, hooks, options=...)`` asks the model, runs the tools it
calls and repeats until the model answers without tool calls or a limit stops the run.

- **Hooks** (``LoopHooks``, all optional): ``before_model(turn, messages)`` runs before each model call and may
  return a ``Stop``; ``around_tool(call, proceed)`` wraps each allowed tool call: ``proceed(args=None)`` runs the
  tool at most once (a second call raises ``RuntimeError``), changed arguments are decided again by the policy
  (a denial gives a refused result), and the hook must return a ``ToolResult`` (else ``TypeError``). It can
  log, change arguments, refuse or replace the result. ``on_usage(usage)`` gets the ``Usage`` of every model
  call, ``on_token(text)`` streamed text. Hooks get copies of calls and arguments, never the history's objects.
- **Limits** are checked before every model call (never in the middle of one): turns, input tokens, cost
  (``Limits.cost_cap_usd`` needs ``RunOptions.cost_fn``, a callable ``(usage, model) -> USD``, or
  ``RunOptions.prices``, a ``PriceTable`` such as the gateway's ``ModelPrices.for_target(target)``; without one
  ``run`` raises ``ValueError``), wall time (``run_timeout``; each tool timeout is cut to the time left). A call
  that reports no usage (some streams) is estimated at characters / 4 and ``RunResult.estimated`` is set, so
  token and cost limits still hold. Per call: output tokens, tool timeout, result size, calls per tool,
  concurrency. A timed-out tool keeps running in a daemon thread (Python cannot kill a thread): tools given a
  timeout must be safe to abandon.
- **Tool policy** (``ToolPolicy``): enabled tools, per-tool call caps and timeouts, and ``decide(call, args)``,
  any callable that returns a ``Decision`` (ALLOW, ASK, DENY) or its string, optionally with a reason. ASK goes
  to ``ToolPolicy.ask(call, args) -> bool``; without one the call is denied. Every decision is in
  ``RunResult.tool_decisions``.
- **Messages:** the caller's ``messages`` are not changed. ``RunResult.messages`` holds them and the new
  messages as plain dicts in the OpenAI shape. An assistant message keeps the vendor fields the server sent
  (also when streamed: message-level delta fields such as ``reasoning_content`` are joined). Tool calls get an
  id when they have none and a unique one when ids repeat. An answer cut by the output limit (finish "length")
  loses its unfinished tool calls, so the history stays valid.
- **Prices:** ``RunOptions.prices`` (a ``PriceTable``) is checked before the first call by pricing a zero
  ``Usage`` for ``RunOptions.model``: a plain ``ModelPrices`` without ``model``, or an unknown or unpriced name,
  is a ``ValueError`` before anything is sent. Recommended for a gateway: ``gateway.prices.for_target(target)``.
  A pricing failure after a call (``cost_fn`` or ``prices`` raising) ends the run with ``RunStatus.ERROR``,
  ``error`` None and the reason; the answer stays in the history without its unanswered tool calls.
- **Errors:** a ``ProviderError`` from the provider (also an answer without choices or an error chunk in a
  stream) ends the run with ``RunStatus.ERROR`` and ``RunResult.error``; messages, usage and cost so far are
  kept. Exceptions from hooks propagate. An exception inside a tool becomes a failed ``ToolResult`` the model
  sees.
- **Streaming** (``RunOptions.stream``): each model call uses ``provider.stream``; text goes to ``on_token`` as it
  arrives and the chunks are folded into the same assistant message, usage and cost as ``complete`` gives, so
  limits, tool turns and the result do not change. Through ``gateway.provider(target)`` the gateway's rules
  hold (fallback only before the first chunk, cost and audit per attempt): a stream that breaks after output
  ends the run with ``RunStatus.ERROR`` and ``RunResult.error`` = ``StreamInterrupted`` (its ``partial`` is the
  text ``on_token`` already got). A stream that breaks after output is counted in ``RunResult.usage`` and
  ``cost_usd``: with the usage the error carries (the gateway's charge), else estimated from the partial text
  (``RunResult.estimated``); one that fails before any text costs nothing. An exception from ``on_token`` (Ctrl-C, ``KeyboardInterrupt``) or arriving
  while the stream is read closes the stream (the HTTP response is released, the gateway records the
  abandoned attempt) and propagates.

Public sources: the OpenAI Chat Completions and Anthropic Messages tool-use documentation (tool call / tool
result turn shape, finish and stop reasons).
"""

from .calls import execute_tool, format_result, parse_arguments
from .core import run
from .options import (Decision, Limits, LoopHooks, PriceTable, RunOptions, RunResult, RunStatus, Stop,
                      ToolDecision, ToolPolicy)
from .stream import estimate_usage, fold_stream

__all__ = ["Decision", "Limits", "LoopHooks", "PriceTable", "RunOptions", "RunResult", "RunStatus", "Stop",
           "ToolDecision", "ToolPolicy", "estimate_usage", "execute_tool", "fold_stream", "format_result",
           "parse_arguments", "run"]
