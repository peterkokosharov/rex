# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Git global options before the subcommand, dropped for deny matching (review 2026-11-30 #9).

``git -C . push`` and ``git --no-pager push`` are the same command as ``git push``; a ``bash(git push*)`` deny
rule must see ``git push``. Best effort, like the rest of the deny scan."""

from __future__ import annotations

import re
import shlex

_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
               "--config-env", "--attr-source"}
_FLAGS = {"-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects", "--literal-pathspecs",
          "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-lazy-fetch",
          "--html-path", "--man-path", "--info-path", "--version", "--help", "--no-advice"}


_REDIRECT_OPTIONS = ("--git-dir", "--work-tree")  # denied, like the GIT_DIR / GIT_WORK_TREE assignments
DENIED_WORD = "rex-denied-git-config"  # command word that rules.py turns into an outright DENY
MAX_ALIAS_DEPTH = 10
_FORBIDDEN_KEY = re.compile(r"^(include\.path|includeif\..*|core\.(?:sshcommand|fsmonitor|hookspath))$",
                            re.IGNORECASE)
_GC = r"GIT_(?:CONFIG_(?:COUNT|KEY_\d+|VALUE_\d+|PARAMETERS|GLOBAL|SYSTEM)|DIR|WORK_TREE|COMMON_DIR)"
GIT_CONFIG_ENV = re.compile(r"\b" + _GC + r"\b")  # a bare name, used for the names of the ``env`` argument
# In a command line only an env ASSIGNMENT (``GIT_CONFIG_COUNT=1 git ...``, ``export`` / ``env`` forms) counts; the
# name as text (``grep -r GIT_CONFIG_COUNT src/``) does not.
GIT_CONFIG_ASSIGN = re.compile(r"(?<![\w./-])" + _GC + r"\s*=")
_ENV_KEYWORD = re.compile(r"\b(?:export|env|declare|typeset)\s")
_GC_WORD = re.compile(r"(?<=\s)" + _GC + r"\b")


def _env_assign(command: str) -> bool:
    """``export`` / ``env`` / ``declare`` / ``typeset`` followed, in the same command part, by a GIT_CONFIG_* name.
    Linear: only the first keyword of a part is looked at (a regex gap here was quadratic over ``env env env ...``)."""
    for part in re.split(r"[;&|\n]", command):
        m = _ENV_KEYWORD.search(part)
        if m and _GC_WORD.search(part, m.end() - 1):
            return True
    return False


def is_git(word: str) -> bool:
    """``git``, ``git.exe``, ``GIT`` and a full path to either (Windows runs them all as git)."""
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in ("git", "git.exe")


def _alias(option: str) -> tuple[str, str] | None:
    """``alias.x=push`` -> ``('x', 'push')`` (name lowercased: git matches alias names case-insensitively)."""
    key, eq, value = option.partition("=")
    return (key[len("alias."):].lower(), value) if eq and key.lower().startswith("alias.") else None


def _denied(option: str) -> bool:
    """A ``-c`` / ``--config-env`` setting that is never allowed: includes and aliases read from the environment."""
    key = option.partition("=")[0].strip()
    return bool(_FORBIDDEN_KEY.match(key))


def strip_git_options(words: list[str], aliases: dict[str, str] | None = None, depth: int = 0) -> list[str]:
    """``['git', '-C', '.', 'push', 'x']`` -> ``['git', 'push', 'x']``; other commands come back unchanged.

    ``git -c alias.x=push x`` is ``git push``: aliases set on the command line are resolved (chained ones too, up
    to ``MAX_ALIAS_DEPTH``; a ``!`` shell alias becomes the command it runs), so a ``git push*`` deny rule still
    matches. ``--config-env=alias.*``, ``--git-dir`` / ``--work-tree``, ``-c include.path`` / ``includeIf.*`` and a too deep alias chain come back
    as ``[DENIED_WORD, ...]``, which the rules deny whatever they say."""
    if not words or not is_git(words[0]):
        return words
    words = ["git"] + words[1:]
    if depth > MAX_ALIAS_DEPTH:
        return [DENIED_WORD, "alias-chain-too-deep"]
    table = dict(aliases or {})
    i, denied = _skip_options(words, table)
    if denied:
        return [DENIED_WORD, denied]
    rest = words[i:]
    if rest and rest[0].lower() in table:
        return strip_git_options(_expand_alias(table[rest[0].lower()], rest[1:]), table, depth + 1)
    return [words[0]] + rest


def _option_value(words: list[str], i: int, inline: str, eq: str) -> str:
    """The value of a ``-c`` / ``--config-env`` option at ``words[i]`` (inline after ``=`` or the next word)."""
    if eq:
        return inline
    return words[i + 1] if i + 1 < len(words) else ""


def _skip_options(words: list[str], table: dict[str, str]) -> tuple[int, str]:
    """``(index of the subcommand, "")`` after the global options; command-line aliases are added to ``table``.
    A denied option comes back as ``(index, option name)``."""
    i = 1
    while i < len(words):
        w = words[i]
        opt, eq, inline = w.partition("=")
        if w in _WITH_VALUE or (eq and opt in _WITH_VALUE):
            if opt in _REDIRECT_OPTIONS:  # like GIT_DIR= / GIT_WORK_TREE=: points git at another repository
                return i, opt
            if opt in ("-c", "--config-env"):
                value = _option_value(words, i, inline, eq)
                if _denied_option(opt, value):
                    return i, opt
                if opt == "-c" and _alias(value):
                    name, target = _alias(value)  # type: ignore[misc]
                    table[name] = target
            i += 1 if eq else 2
        elif w in _FLAGS:
            i += 1
        else:
            break
    return i, ""


def _denied_option(opt: str, value: str) -> bool:
    """``-c`` / ``--config-env`` value that is never allowed."""
    return _denied(value) or (opt == "--config-env" and value.lower().startswith("alias."))


def _expand_alias(value: str, args: list[str]) -> list[str]:
    """The command line an alias stands for, with the remaining ``args`` appended."""
    value = value.strip()
    try:
        expanded = shlex.split(value.lstrip("!"))
    except ValueError:
        expanded = value.lstrip("!").split()
    shell = value.startswith("!")  # a shell alias runs its own command line, not a git subcommand
    return expanded + args if shell else ["git"] + expanded + args


def config_injection(args: dict, subjects: list[str]) -> bool:
    """Always denied: GIT_CONFIG_* / GIT_DIR / GIT_WORK_TREE / GIT_COMMON_DIR assignments in the command or ``env`` argument, ``-c include.path``,
    ``-c core.sshCommand`` / ``core.fsmonitor`` / ``core.hooksPath``, ``--config-env=alias.*``
    (``subjects`` carry the marker word those leave behind)."""
    env = args.get("env")
    names = " ".join(str(k) for k in env) if isinstance(env, dict) else ""
    command = str(args.get("command", ""))
    return bool(GIT_CONFIG_ASSIGN.search(command) or _env_assign(command) or GIT_CONFIG_ENV.search(names)
                or any(DENIED_WORD in s for s in subjects))
