# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Git global options before the subcommand, dropped for deny matching (review 2026-11-30 #9).

``git -C . push`` and ``git --no-pager push`` are the same command as ``git push``; a ``bash(git push*)`` deny
rule must see ``git push``. Best effort, like the rest of the deny scan."""

from __future__ import annotations

_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
               "--config-env", "--attr-source"}
_FLAGS = {"-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects", "--literal-pathspecs",
          "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-lazy-fetch",
          "--html-path", "--man-path", "--info-path", "--version", "--help"}


def strip_git_options(words: list[str]) -> list[str]:
    """``['git', '-C', '.', 'push', 'x']`` -> ``['git', 'push', 'x']``; other commands come back unchanged."""
    if not words or words[0] != "git":
        return words
    i = 1
    while i < len(words):
        w = words[i]
        if w in _WITH_VALUE:
            i += 2
        elif w in _FLAGS or w.split("=", 1)[0] in _WITH_VALUE and "=" in w:
            i += 1
        else:
            break
    return [words[0]] + words[i:]
