# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Audit events of the gateway and where they go (rexlib design 2.1, "Audit").

    gateway = Gateway(config, GatewayOptions(storage=store))                 # events go to store.append_audit
    gateway = Gateway(config, GatewayOptions(audit=JsonlAuditSink("gateway-audit.jsonl")))
    store.query_audit(kind="gateway.call", limit=20)                         # newest 20, in append order

One ``AuditEvent`` (kind ``gateway.call``) per attempt: one per model tried, so a call that fell back from one model
to the next leaves two events. Fields: ``ts`` (wall POSIX seconds), ``target`` (what the caller asked for),
``class_name`` (the class charged), ``model`` (model id), ``provider``, ``outcome`` (``ok``: the model answered,
``error``: it failed), ``ms`` (duration on the monotonic clock), ``status`` (HTTP status of a failure), ``error``
(the ``ProviderError`` kind; ``storage`` when the answer arrived but its cost could not be recorded), the four token
counts, ``usd``, ``streamed``, ``estimated`` (tokens estimated from characters), ``priced`` and ``extra``.

Privacy: an event never holds a prompt, an answer, a tool argument or a key, so the log can be shared for a cost
review. The only way in for anything else is ``extra``: fields the APP adds on purpose through
``GatewayOptions.audit_extra(request) -> mapping`` (a session id, a user name; or message bodies, if the app
explicitly chooses to log them). ``extra`` never overrides a standard field; ``session`` and ``user`` in it are
indexed by every ``Storage``.

Sinks (an ``AuditSink`` is any callable taking one ``AuditEvent``): ``StorageAuditSink`` (``append_audit``; the
gateway's default when ``GatewayOptions.storage`` is given), ``JsonlAuditSink`` (one JSON line per event, appended
to a file), ``LoggingAuditSink`` (one JSON line per event to a ``logging`` logger, ``rexlib.audit`` by default).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

from rexlib.storage import Storage

GATEWAY_CALL = "gateway.call"
OK = "ok"
ERROR = "error"
_EMPTY: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True)
class AuditEvent:
    """One attempt of a gateway call (see the module docstring); ``to_dict()`` is the plain record a sink writes."""

    ts: float
    target: str
    class_name: str
    model: str
    provider: str
    outcome: str
    ms: float
    status: int | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    usd: float = 0.0
    streamed: bool = False
    estimated: bool = False
    priced: bool = True
    extra: Mapping[str, Any] = field(default=_EMPTY)
    kind: str = GATEWAY_CALL

    def to_dict(self) -> dict[str, Any]:
        """The event as one flat dict: ``extra``'s fields first, every standard field over them."""
        record: dict[str, Any] = dict(self.extra)
        for name in self.__dataclass_fields__:
            if name != "extra":
                record[name] = getattr(self, name)
        return record


class AuditSink(Protocol):
    """Where audit events go: any callable taking one ``AuditEvent``."""

    def __call__(self, event: AuditEvent, /) -> None: ...


class StorageAuditSink:
    """Each event to ``storage.append_audit`` (indexed by ``kind``, ``ts``, ``session``, ``user``)."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def __repr__(self) -> str:
        return f"StorageAuditSink({type(self.storage).__name__})"

    def __call__(self, event: AuditEvent, /) -> None:
        self.storage.append_audit(event.to_dict())


class JsonlAuditSink:
    """Each event as one JSON line appended to ``path`` (UTF-8; the file is opened per event, so it may be rotated
    or moved between events; the folder must exist). Safe to share between threads of one process."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = os.fspath(path)
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"JsonlAuditSink({self.path!r})"

    def __call__(self, event: AuditEvent, /) -> None:
        line = json_line(event)
        with self._lock, open(self.path, "a", encoding="utf-8", newline="\n") as out:
            out.write(line + "\n")


class LoggingAuditSink:
    """Each event as one JSON line to a ``logging`` logger (a name or a ``Logger``; default ``rexlib.audit``) at
    ``level``. rexlib configures no handler: the app decides where the log goes."""

    def __init__(self, logger: logging.Logger | str = "rexlib.audit", level: int = logging.INFO) -> None:
        self.logger = logging.getLogger(logger) if isinstance(logger, str) else logger
        self.level = level

    def __repr__(self) -> str:
        return f"LoggingAuditSink({self.logger.name!r})"

    def __call__(self, event: AuditEvent, /) -> None:
        self.logger.log(self.level, "%s", json_line(event))


def json_line(event: AuditEvent) -> str:
    """The event as one line of canonical JSON (sorted keys; ``ValueError`` for data that is not plain JSON)."""
    return json.dumps(event.to_dict(), sort_keys=True, ensure_ascii=False, allow_nan=False, default=_refuse)


def _refuse(value: object) -> object:
    raise ValueError(f"audit event field of type {type(value).__name__} is not plain JSON data")
