# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``open_storage(url)``: the URL scheme picks a factory from a plain ``name -> factory`` table.

``BACKENDS`` is read-only (rexlib keeps no process-wide state). An app that adds a backend passes its own table::

    backends = {**rexlib.storage.BACKENDS, "oracle": open_oracle}
    store = open_storage("oracle://host:1521/service", backends=backends)

A factory takes the whole URL and returns a ``Storage``. Credentials never sit in the URL (a password in it is
refused); a backend takes them from the key store. Errors name the scheme, never the URL.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from urllib.parse import urlsplit

from .base import Storage, StorageFactory
from .sqlite import SqliteStorage

BACKENDS: Mapping[str, StorageFactory] = MappingProxyType({"sqlite": SqliteStorage.from_url})


def open_storage(url: str, *, backends: Mapping[str, StorageFactory] | None = None) -> Storage:
    """Open the storage the URL names: ``sqlite:///~/.rex/rex.db``, ``sqlite://:memory:`` or a scheme of
    ``backends`` (default ``BACKENDS``)."""
    if not isinstance(url, str) or "://" not in url:
        raise ValueError("storage URL must look like <scheme>://..., e.g. sqlite:///~/.rex/rex.db")
    scheme = url.partition("://")[0].lower()
    table = BACKENDS if backends is None else backends
    factory = table.get(scheme)
    if factory is None:
        raise ValueError(f"unknown storage backend {scheme!r}; known: {sorted(table)}")
    try:
        password = urlsplit(url).password
    except ValueError:
        password = None
    if password is not None:
        raise ValueError(f"{scheme} storage URL carries a password; credentials come from the key store")
    return factory(url)
