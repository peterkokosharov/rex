# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Cost math, the cost ledger and the daily cap: ``Price`` x ``Usage``, ``CostMeter``, ``CostCapExceeded``.

- ``cost_usd(price, usage)``: USD of one call; ``Price`` is USD per million tokens (the unit providers publish),
  the four token counts of ``Usage`` each have their own price (input without cache, output, cache read, cache
  write, as the providers report them).
- ``estimate_usage(request, completion)``: about 4 characters per token, for an answer without usage (the same
  rule as ``rexlib.loop``); the cost record then says ``estimated: true``.
- ``day_bounds(now, tz)``: POSIX seconds of the local midnight that starts the day of ``now`` and of the next one,
  in the ``GatewayConfig.timezone`` zone (``None`` = the system's local time).
- ``CostMeter(storage, *, clock, timezone)``: the cost records of a ``Storage`` (written by the ``Gateway`` after
  each answer, readable by any app): ``charge(scope, usage, price, **fields)`` records one call,
  ``record(entry)`` any entry (a per-user budget, ``scope = "user:ann"``), ``spent(scope, since=None)`` sums
  (``None`` = since the last local midnight), ``day()`` gives the bounds of today, ``check(scope, cap)`` raises
  ``CostCapExceeded``. A ``StorageError`` passes through as is (the ``Gateway`` turns it into ``LedgerError``).
- ``CostCapExceeded``: a ``ProviderError`` of kind ``cost_cap`` (never retryable): the class's soft daily cap is
  spent; it holds until ``resets_at``.
- ``LedgerError``: a ``ProviderError`` of kind ``storage`` (never retryable): the cost ledger failed. Before
  dispatch (reading what was spent) nothing was sent and ``completion`` is None; after dispatch (recording the
  cost) the paid answer is kept in ``completion``. The ``StorageError`` is the ``__cause__``.

The cap is soft: it is checked before each call against what the storage has recorded, so calls running in
parallel can overshoot it by their own cost.
"""

from __future__ import annotations

import datetime
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from rexlib.messages import ChatCompletion, ChatMessage, Usage
from rexlib.providers.base import ChatRequest
from rexlib.providers.errors import ProviderError
from rexlib.storage import Storage

from .config import Price, resolve_timezone

CHARS_PER_TOKEN = 4
PER_MILLION = 1_000_000


class CostCapExceeded(ProviderError):
    """The soft daily cap of ``class_name`` is spent (``spent`` >= ``cap`` USD) until ``resets_at`` (POSIX
    seconds of the next local midnight). Not retryable before then."""

    COST_CAP = "cost_cap"

    def __init__(self, class_name: str, spent: float, cap: float, resets_at: float) -> None:
        super().__init__(f"daily cost cap of class {class_name!r} reached: {spent:.4f} of {cap:.4f} USD spent "
                         "today", kind=self.COST_CAP, status=None)
        self.class_name = class_name
        self.spent = spent
        self.cap = cap
        self.resets_at = resets_at


class LedgerError(ProviderError):
    """The cost ledger (``Storage``) failed; ``completion`` is the answer already received (after dispatch) or
    None (before dispatch, nothing was sent). ``rexlib.run`` returns a partial result whose ``error`` is this."""

    def __init__(self, message: str, completion: ChatCompletion | None = None) -> None:
        super().__init__(message, kind=ProviderError.STORAGE)
        self.completion = completion


def cost_usd(price: Price, usage: Usage) -> float:
    """USD of one call: each token count times its price per million tokens."""
    total = (usage.input_tokens * price.input + usage.output_tokens * price.output
             + usage.cache_read_tokens * price.cache_read + usage.cache_write_tokens * price.cache_write)
    return total / PER_MILLION


def estimate_usage(request: ChatRequest, completion: ChatCompletion) -> Usage:
    """Input tokens from the characters of the request messages and tools, output tokens from the answer's
    message (text and tool calls), about ``CHARS_PER_TOKEN`` characters per token, at least 1 each."""
    sent = sum(len(_text_of(m)) for m in request.messages) + len(_dump(request.tools or []))
    choice = completion.choices[0] if completion.choices else {}
    answer = _dump(choice.get("message") or {})
    return Usage(input_tokens=max(sent // CHARS_PER_TOKEN, 1), output_tokens=max(len(answer) // CHARS_PER_TOKEN, 1))


def _text_of(message: ChatMessage | Mapping[str, Any]) -> str:
    if isinstance(message, ChatMessage):
        return _dump(message.to_dict())
    return _dump(message)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def day_bounds(now: float, tz: datetime.tzinfo | None) -> tuple[float, float]:
    """POSIX seconds of the midnight that starts the day of ``now`` in ``tz`` and of the next midnight (a day
    may be 23 or 25 hours long around a daylight-saving change)."""
    if tz is None:
        today = datetime.datetime.fromtimestamp(now).date()
        start = datetime.datetime.combine(today, datetime.time())
        end = datetime.datetime.combine(today + datetime.timedelta(days=1), datetime.time())
    else:
        today = datetime.datetime.fromtimestamp(now, tz).date()
        start = datetime.datetime.combine(today, datetime.time(), tzinfo=tz)
        end = datetime.datetime.combine(today + datetime.timedelta(days=1), datetime.time(), tzinfo=tz)
    return start.timestamp(), end.timestamp()


class CostMeter:
    """The cost records of ``storage`` (rexlib design 2.1, "Costs"): what was spent per scope (a class, a user, a
    project ...) and since when. The day starts at local midnight of ``timezone`` (a ``tzinfo``, an IANA name,
    ``"UTC"``, or ``None`` = the system's local time) on the wall ``clock`` (POSIX seconds). Holds no totals of
    its own: every answer comes from the storage, so it survives a restart and is shared by every meter and
    gateway on the same storage. Safe to share between threads when the storage is."""

    def __init__(self, storage: Storage, *, clock: Callable[[], float] = time.time,
                 timezone: datetime.tzinfo | str | None = None) -> None:
        self.storage = storage
        self.clock = clock
        self.timezone = resolve_timezone(timezone) if isinstance(timezone, str) or timezone is None else timezone

    def __repr__(self) -> str:
        return f"CostMeter(storage={type(self.storage).__name__}, timezone={self.timezone!r})"

    def day(self) -> tuple[float, float]:
        """POSIX seconds of the last local midnight and of the next one."""
        return day_bounds(self.clock(), self.timezone)

    def spent(self, scope: str, since: float | None = None) -> float:
        """USD recorded for ``scope`` since ``since`` (POSIX seconds; ``None`` = the last local midnight)."""
        return self.storage.spent(scope, self.day()[0] if since is None else since)

    def check(self, scope: str, cap: float | None) -> None:
        """``CostCapExceeded`` when ``scope`` has spent ``cap`` USD or more today (``None`` = no cap)."""
        if cap is None:
            return
        start, end = self.day()
        spent = self.storage.spent(scope, start)
        if spent >= cap:
            raise CostCapExceeded(scope, spent, cap, end)

    def record(self, entry: Mapping[str, Any]) -> None:
        """Record one cost entry (``scope``, ``usd``, any further plain fields); ``ts`` defaults to ``clock()``."""
        self.storage.record_cost({"ts": self.clock(), **entry})

    def charge(self, scope: str, usage: Usage, price: Price | None, **fields: Any) -> dict[str, Any]:
        """Record one call: ``usd`` = ``price`` x ``usage`` (0 when ``price`` is None: ``priced: false``), the
        four token counts, ``ts``, plus ``fields`` (``model``, ``target``, ``estimated`` ...). Returns the entry."""
        entry = {**fields, "scope": scope, "usd": cost_usd(price, usage) if price is not None else 0.0,
                 "ts": self.clock(), "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                 "cache_read_tokens": usage.cache_read_tokens, "cache_write_tokens": usage.cache_write_tokens,
                 "priced": price is not None}
        self.storage.record_cost(entry)
        return entry
