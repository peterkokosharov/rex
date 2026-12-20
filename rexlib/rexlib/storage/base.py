# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The ``Storage`` protocol, its error type and the shared record checks every backend uses.

Records are plain data: an audit event, a cost entry and a session are JSON-serialisable dicts. Timestamps are
POSIX seconds (``float``). A few fields are indexed by every backend so they can be filtered or summed:

- audit event: ``kind`` (required, non-empty ``str``), ``ts`` (default: now), ``session``, ``user`` (``str`` or
  absent);
- cost entry: ``scope`` (required, non-empty ``str``: a model class, ``user:<name>``, ``project:<name>`` ...),
  ``usd`` (required, finite, ``>= 0``), ``ts`` (default: now); any further fields (model, tokens, session) are
  kept with the entry;
- session: an id (non-empty ``str``) and a dict.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from typing import Any, Protocol, Self, runtime_checkable

AUDIT_FILTERS = ("kind", "session", "user", "since", "until", "limit")


class StorageError(RuntimeError):
    """A backend failure (database locked, disk full, closed store, schema newer than this rexlib)."""


@runtime_checkable
class Storage(Protocol):
    """Accounting, audit and session records behind one small interface (dicts, timestamps and strings only).

    ``query_audit`` filters: ``kind``, ``session``, ``user`` (equal), ``since`` (``ts >=``), ``until``
    (``ts <``), ``limit`` (the NEWEST N matching events); an unknown filter is a ``ValueError``. Results are
    copies in append (insertion) order, never sorted by ``ts`` (a caller may append events with older ``ts``).
    ``spent(scope, since)`` is the sum of ``usd`` of the cost entries of ``scope`` with ``ts >= since``.
    ``save_session`` replaces a session; ``delete_session`` returns whether one was there. ``migrate()`` brings
    the schema to the current version and is idempotent. ``close()`` is idempotent; any other call after it raises
    ``StorageError``. A store is a context manager (``with open_storage(url) as store:``; leaving closes it).
    Implementations are safe to share between threads.
    """

    def __enter__(self) -> Self: ...

    def __exit__(self, *exc: object) -> None: ...

    def append_audit(self, event: Mapping[str, Any]) -> None: ...

    def query_audit(self, **filters: Any) -> list[dict[str, Any]]: ...

    def record_cost(self, entry: Mapping[str, Any]) -> None: ...

    def spent(self, scope: str, since: float) -> float: ...

    def save_session(self, session_id: str, data: Mapping[str, Any]) -> None: ...

    def load_session(self, session_id: str) -> dict[str, Any] | None: ...

    def delete_session(self, session_id: str) -> bool: ...

    def migrate(self) -> None: ...

    def close(self) -> None: ...


StorageFactory = Callable[[str], Storage]


def to_json(value: Mapping[str, Any], what: str) -> str:
    """Canonical JSON of a record; ``ValueError`` when it is not plain JSON data (also NaN / infinity)."""
    if not isinstance(value, Mapping):
        raise TypeError(f"{what} must be a mapping, got {type(value).__name__}")
    try:
        return json.dumps(dict(value), sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} is not plain JSON data: {exc}") from None


def _text(record: Mapping[str, Any], key: str, what: str, *, required: bool) -> str | None:
    value = record.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} field {key!r} must be a non-empty string")
    return value


def timestamp(value: Any, what: str) -> float:
    """A finite number of POSIX seconds (``bool`` refused)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number of seconds, got {value!r}")
    return float(value)


def audit_record(event: Mapping[str, Any], now: float) -> tuple[dict[str, Any], str | None, str | None]:
    """The event with ``ts`` filled in, plus its ``session`` and ``user``; raises on a bad event."""
    if not isinstance(event, Mapping):
        raise TypeError(f"audit event must be a mapping, got {type(event).__name__}")
    record = dict(event)
    _text(record, "kind", "audit event", required=True)
    record["ts"] = timestamp(record.get("ts", now), "audit event 'ts'")
    session = _text(record, "session", "audit event", required=False)
    return record, session, _text(record, "user", "audit event", required=False)


def cost_record(entry: Mapping[str, Any], now: float) -> dict[str, Any]:
    """The cost entry with ``ts`` filled in; raises on a missing scope or a bad amount."""
    if not isinstance(entry, Mapping):
        raise TypeError(f"cost entry must be a mapping, got {type(entry).__name__}")
    record = dict(entry)
    _text(record, "scope", "cost entry", required=True)
    usd = record.get("usd")
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not math.isfinite(usd) or usd < 0:
        raise ValueError(f"cost entry 'usd' must be a finite amount of US dollars >= 0, got {usd!r}")
    record["usd"] = float(usd)
    record["ts"] = timestamp(record.get("ts", now), "cost entry 'ts'")
    return record


def audit_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    """Checked ``query_audit`` filters (unknown names and wrong types refused)."""
    unknown = sorted(set(filters) - set(AUDIT_FILTERS))
    if unknown:
        raise ValueError(f"unknown audit filter(s) {unknown}; known: {list(AUDIT_FILTERS)}")
    checked = {k: v for k, v in filters.items() if v is not None}
    for key in ("kind", "session", "user"):
        if key in checked and not isinstance(checked[key], str):
            raise ValueError(f"audit filter {key!r} must be a string")
    for key in ("since", "until"):
        if key in checked:
            checked[key] = timestamp(checked[key], f"audit filter {key!r}")
    limit = checked.get("limit")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise ValueError(f"audit filter 'limit' must be a positive int, got {limit!r}")
    return checked


def session_id_of(session_id: Any) -> str:
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("session id must be a non-empty string")
    return session_id
