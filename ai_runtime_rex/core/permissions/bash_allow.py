# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The auto-allow whitelist (split out of ``bash_parse.py``, SM step 14). Only role profiles still use it:
rex's own rules never auto-allow bash (``SecurityManager(bash_asks=True)``)."""

from __future__ import annotations

import re

_SAFE_CHARS = re.compile(r"[A-Za-z0-9 _.,:=+@/'\"-]*")


def allow_blocker(command: str) -> str:
    """Why ``command`` can never be auto-allowed, or ``""`` (whitelist, not a parser).

    Only a single simple command made of safe characters is eligible: ASCII
    letters, digits, space and ``- _ . / , : = + @``, plus plain ``'`` / ``"``
    quotes around whole words. Everything else (dollar, backtick, backslash,
    ``! # % ^ * ? [ ] { } ( ) < > ; & | ~``, tab, newline, control and non-ASCII
    characters, an unbalanced quote) is never auto-allowed, so no shell syntax
    has to be understood.
    """
    if not command.strip():
        return "empty command"
    if not _SAFE_CHARS.fullmatch(command):
        return "it has characters outside the safe set"
    first = command.split()[0]
    if "=" in first or first.startswith("-"):
        # `ls=1 echo x` is an assignment followed by the next word, not `ls`.
        return "the first word is an assignment or an option"
    quote = ""
    for i, c in enumerate(command):
        if quote:
            if c == quote:
                quote = ""
                if i + 1 < len(command) and command[i + 1] != " ":
                    return "quotes must surround whole words"
        elif c in "'\"":
            if i and command[i - 1] not in " =":
                return "quotes must surround whole words"
            quote = c
    if quote:
        return "unbalanced quote"
    return ""
