# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Hard deny (security steps 7d, 7g): a command that hits ``bash-deny.txt`` (power, session, self-kill, disk,
privilege heads, or a ``[text]`` API name anywhere in the text) is refused in every mode, also with
``--dangerously-skip-permissions``. The tables live in the data file (see :mod:`cmd_lists`); this module applies them."""

from __future__ import annotations

import os
from typing import Any

from .cmd_lists import Lists
from .cmd_overrides import for_workspace
from .cmd_norm import FAMILIES, Normalised, normalise

MESSAGE = "Permission denied (bash-deny.txt [{}]: '{}' is on rex's denied command list; rex never does this, in any mode)"
_DIALECTS = {"powershell": ("ps",), "cmd": ("cmd",)}  # every other shell kind is a POSIX one


def dialects(shell: str | None) -> tuple[str, ...]:
    """The dialects ``shell`` (sh, bash, powershell, cmd; None = not known, all of them) is lexed as."""
    return _DIALECTS.get(shell, ("posix",)) if shell else FAMILIES


def deny_message(norm: Normalised, lists: Lists) -> str | None:
    """The refusal message when a command of ``norm`` hits a denied head (level 2) or any seen text holds a denied
    API name (``[text]``), else None."""
    for call in norm.calls:
        rule = lists.deny_hit(call)
        if rule and not (rule.section == "privilege" and call.head in lists.optin):  # opted in: bash_policy asks instead
            return MESSAGE.format(rule.section, call.raw[:60])
    low = [t.casefold() for t in norm.texts]
    word = next((n for n in lists.texts if any(n in t for t in low)), None)
    return MESSAGE.format("text", word) if word else None


def refusal(command: str, shell: str | None = None, lists: Lists | None = None) -> str | None:
    """The refusal message if ``command`` hits the denied list (shipped + override files of the working folder, which is
    the workspace), else None. Errors propagate: callers fail closed."""
    lists = lists or for_workspace(os.getcwd())
    return deny_message(normalise(command, dialects(shell), lists.known), lists)


def shell_kind(config: Any) -> str | None:
    """The kind of the shell the bash tool uses (``sh`` in the Docker guard); None when it is not known."""
    from ..bash import config_shell, shell_choice
    if config is None:
        return None
    if not config.get("cli.unsafe_local_tools"):
        return "sh"
    choice = shell_choice(config)
    shell = config_shell(config) if choice == "auto" else None
    return (shell.kind if shell else None) if choice == "auto" else _recorded_kind(config, choice)


def _recorded_kind(config: Any, choice: str) -> str:
    """``bash`` is only trusted when the recorded ``tools.shell_path`` is a bash / sh / dash; zsh, ksh, fish, csh give
    their own kind and an unknown name counts as ``ksh``, so that the glob rules turn conservative (step 7s)."""
    from ..bash import _FAMILY, shell_family
    path = str(config.get("tools.shell_path") or "")
    if choice != "bash" or not path:
        return choice
    name = os.path.basename(path.replace(chr(92), "/")).lower().removesuffix(".exe").rstrip("-0123456789.")
    return shell_family(path) if name in _FAMILY else "ksh"
