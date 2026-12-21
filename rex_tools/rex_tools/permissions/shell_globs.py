# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7s: unquoted glob forms that rex's matcher (Python glob, bash rules) cannot follow ask on every shell:
``**`` (zsh and bash with globstar recurse), a glob followed by a ``(...)`` qualifier, ``=cmd``, a ``^`` glob. For a
shell that is not bash / sh / dash (zsh, ksh, fish, csh, unknown) every unquoted glob character asks."""

from __future__ import annotations

import re

CONSERVATIVE = frozenset(("zsh", "ksh", "fish", "csh"))
_ANY_GLOB = re.compile(r"[*?]|\[.*\]")
_SEPARATORS = " \t\r\n;|&<>()"


def _word_problem(word: str, conservative: bool) -> str | None:
    if "**" in word:
        return "has a '**' glob (the shell may recurse into folders rex cannot follow)"
    if re.match(r"=[\w.]", word):
        return "has an '=command' word (zsh expands it to a path)"
    if word.startswith("^") and _ANY_GLOB.search(word):
        return "has a '^' glob (a zsh negation rex cannot follow)"
    if conservative and _ANY_GLOB.search(word):
        return "has a glob and the shell is not known to be bash (globs differ between shells)"
    return None


def glob_problem(command: str, shell: str | None) -> str | None:
    """Why ``command`` asks because of an unquoted glob form, or None. Quoted text is ignored (it becomes ``'``)."""
    if shell in ("powershell", "cmd"):
        return None
    conservative = shell in CONSERVATIVE
    word, quote, i = "", "", 0
    while i <= len(command):
        c = command[i] if i < len(command) else " "
        i += 1
        if quote:
            word += "'"
            quote = "" if c == quote else quote
        elif c in "'\"":
            word, quote = word + "'", c
        elif c == chr(92) and i < len(command):
            word, i = word + "'", i + 1
        elif c == "(" and word[-1:] in ("*", "?", "]"):
            return "has a glob qualifier '(...)' (zsh) that rex cannot follow"
        elif c in _SEPARATORS:
            why = _word_problem(word, conservative)
            if why:
                return why
            word = ""
        else:
            word += c
    return None
