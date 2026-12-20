# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Key lookup for the router: the value of the variable a model entry names in ``key_env``, read at call time.

This is the only gateway module that reads the process environment (the rules test allows it here and nowhere
else in the gateway tier), and it reads only the variables named by ``key_env``. A key value is returned to the
provider object that sends it and is never put into a message, a notice, a cost record or a ``repr``; messages
name the variable, never its content.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping

KeyLookup = Callable[[str], str | None]


def key_lookup(env: Mapping[str, str] | None) -> KeyLookup:
    """A function ``name -> key or None`` over ``env`` (a test's dict), or over the live process environment
    when ``env`` is None (read on every call, so a key set or rotated later is seen; a blank or non-string value
    counts as missing)."""
    if env is None:
        return _from_process
    table = env

    def lookup(name: str) -> str | None:
        value = table.get(name)
        return value.strip() or None if isinstance(value, str) else None  # a non-str value counts as missing

    return lookup


def _from_process(name: str) -> str | None:
    return (os.environ.get(name) or "").strip() or None


def key_resolver(lookup: KeyLookup, name: str) -> Callable[[], str | None]:
    """The ``api_key`` callable a provider calls before every request (``rexlib.providers.transport.ApiKey``)."""

    def resolve() -> str | None:
        return lookup(name)

    return resolve
