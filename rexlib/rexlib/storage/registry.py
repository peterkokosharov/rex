# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``open_storage(url)``: the URL scheme picks a factory from a plain ``name -> factory`` table.

``BACKENDS`` is read-only (rexlib keeps no process-wide state). An app that adds a backend passes its own table::

    backends = {**rexlib.storage.BACKENDS, "oracle": open_oracle}
    store = open_storage("oracle://host:1521/service", backends=backends)

A factory takes the whole URL and returns a ``Storage``. Credentials never sit in the URL (a password in it is
refused); a backend takes them from the key store. The scheme must match ``^[a-z][a-z0-9+.-]*$`` (compared in
lower case); errors name a valid scheme and nothing else of the URL.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from urllib.parse import urlsplit

from .base import Storage, StorageFactory
from .sqlite import SqliteStorage

BACKENDS: Mapping[str, StorageFactory] = MappingProxyType({"sqlite": SqliteStorage.from_url})
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*")


def open_storage(url: str, *, backends: Mapping[str, StorageFactory] | None = None) -> Storage:
    """Open the storage the URL names: ``sqlite:///~/.rex/rex.db``, ``sqlite://:memory:`` or a scheme of
    ``backends`` (default ``BACKENDS``)."""
    if not isinstance(url, str) or "://" not in url:
        raise ValueError("storage URL must look like <scheme>://..., e.g. sqlite:///~/.rex/rex.db")
    scheme = url.partition("://")[0].lower()
    if not _SCHEME.fullmatch(scheme):
        raise ValueError("storage URL scheme is not valid (letters, digits, '+', '-', '.'; a letter first)")
    table = BACKENDS if backends is None else backends
    factory = table.get(scheme)
    if factory is None:
        raise ValueError(f"unknown storage backend {scheme!r}; known: {sorted(table)}")
    try:
        password = urlsplit(url).password
    except ValueError:
        raise ValueError(f"{scheme} storage URL cannot be parsed") from None
    if password is not None:
        raise ValueError(f"{scheme} storage URL carries a password; credentials come from the key store")
    return factory(url)
