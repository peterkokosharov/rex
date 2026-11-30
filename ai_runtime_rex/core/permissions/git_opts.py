# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Git global options before the subcommand, dropped for deny matching (review 2026-11-30 #9).

``git -C . push`` and ``git --no-pager push`` are the same command as ``git push``; a ``bash(git push*)`` deny
rule must see ``git push``. Best effort, like the rest of the deny scan."""

from __future__ import annotations

import shlex

_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
               "--config-env", "--attr-source"}
_FLAGS = {"-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects", "--literal-pathspecs",
          "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-lazy-fetch",
          "--html-path", "--man-path", "--info-path", "--version", "--help", "--no-advice", 
          "--no-optional-locks", "--no-lazy-fetch"}


def _alias(option: str) -> tuple[str, str] | None:
    """``alias.x=push`` -> ``('x', 'push')``; anything else -> None."""
    key, eq, value = option.partition("=")
    return (key[len("alias."):], value) if eq and key.lower().startswith("alias.") else None


def strip_git_options(words: list[str]) -> list[str]:
    """``['git', '-C', '.', 'push', 'x']`` -> ``['git', 'push', 'x']``; other commands come back unchanged.

    ``git -c alias.x=push x`` is ``git push``: an alias set on the command line is resolved (a ``!`` shell alias
    becomes the command it runs), so a ``git push*`` deny rule still matches."""
    if not words or words[0] != "git":
        return words
    i, aliases = 1, {}
    while i < len(words):
        w = words[i]
        if w in _WITH_VALUE:
            if w == "-c" and i + 1 < len(words) and _alias(words[i + 1]):
                name, value = _alias(words[i + 1])  # type: ignore[misc]
                aliases[name] = value
            i += 2
        elif w in _FLAGS or w.split("=", 1)[0] in _WITH_VALUE and "=" in w:
            i += 1
        else:
            break
    rest = words[i:]
    if rest and rest[0] in aliases:
        value = aliases[rest[0]].strip()
        try:
            expanded = shlex.split(value.lstrip("!"))
        except ValueError:
            expanded = value.lstrip("!").split()
        shell = value.startswith("!")  # a shell alias runs its own command line, not a git subcommand
        return strip_git_options(expanded + rest[1:] if shell else ["git"] + expanded + rest[1:])
    return [words[0]] + rest
