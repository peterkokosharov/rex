# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Accounting, audit and session records behind one small ``Storage`` protocol (rexlib design R11, step DB1).

    with open_storage("sqlite:///~/.rex/rex.db") as store:      # or "sqlite://:memory:"
        store.record_cost({"scope": "large", "usd": 0.012, "model": "m1"})
        store.spent("large", since=start_of_day)
        store.append_audit({"kind": "gateway.call", "session": "s1", "outcome": "ok"})
        store.query_audit(kind="gateway.call", since=start_of_day, limit=100)

- ``Storage``: the protocol (``append_audit``, ``query_audit``, ``record_cost``, ``spent``, ``save_session``,
  ``load_session``, ``delete_session``, ``migrate``, ``close``; a context manager whose exit closes); audit
  results in append order, ``limit`` = the newest N; records and their indexed fields in ``rexlib.storage.base``.
- ``SqliteStorage``: the stdlib ``sqlite3`` backend (WAL, schema version + forward migrations, owner-only file).
  It is the only rexlib module that imports ``sqlite3``.
- ``open_storage(url, backends=None)`` and ``BACKENDS``: the ``name -> factory`` table; other backends (Oracle,
  MS SQL Server ...) plug in at app level by passing an extended table.
- ``rexlib.storage.contract``: the checks every backend must pass (``run_contract(factory)``).

Public sources: the Python ``sqlite3`` documentation and the SQLite documentation.
"""

from .base import Storage, StorageError, StorageFactory
from .registry import BACKENDS, open_storage
from .sqlite import SCHEMA_VERSION, SqliteStorage

__all__ = ["BACKENDS", "SCHEMA_VERSION", "SqliteStorage", "Storage", "StorageError", "StorageFactory",
           "open_storage"]
