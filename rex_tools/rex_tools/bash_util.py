# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Helpers of the bash tool (split out of ``bash.py``, which re-exports the public names): the credential scrub
of the command environment, the timeout bounds and the shell-path sanity check."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from typing import Any

from rexlib.proc import drop_skip_env

# Variables that look like credentials are never passed to agent commands.
# This scrub and the `git push` check below are guard rails against accidents,
# NOT a security boundary: on Linux a command can still read the parent's
# environment from /proc/<ppid>/environ. Real isolation needs the Docker guard.
_SECRET_NAME_PARTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL",
                      "AUTH", "COOKIE", "DATABASE_URL")
_SECRET_SUFFIXES = ("_PAT", "_PASS", "_PWD")  # DB_PASS, SMTP_PASS (PWD itself is the cwd)
_SECRET_PREFIXES = ("AI_REX_LITELLM", "RUNTIME_LITELLM", "LITELLM")
# Exact names that match a secret pattern but are needed and hold no secret
# themselves (XAUTHORITY is the path X11 GUI programs need to find their cookie).
_NOT_SECRET_NAMES = frozenset({"XAUTHORITY"})


def is_secret_env_name(name: str) -> bool:
    upper = name.upper()
    if upper in _NOT_SECRET_NAMES:
        return False
    return (
        upper.startswith(_SECRET_PREFIXES)
        or upper.endswith(_SECRET_SUFFIXES)
        or any(part in upper for part in _SECRET_NAME_PARTS)
    )


def is_secret_env(name: str, value: str) -> bool:
    """Name looks like a credential, or a proxy URL carries user:pass@."""
    if is_secret_env_name(name):
        return True
    return "PROXY" in name.upper() and "@" in (value or "")


def scrubbed_env(base: Mapping[str, str] | None = None, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy of the environment without credential-like variables.

    PATH, HOME/USERPROFILE, SYSTEMROOT, TEMP/TMP, LANG and other ordinary
    variables are kept so commands still work on Windows, Linux and macOS.
    """
    source = dict(os.environ if base is None else base)
    if extra:
        source.update(extra)
    return drop_skip_env({k: v for k, v in source.items() if not is_secret_env(k, v)})


MIN_TIMEOUT = 1
MAX_TIMEOUT = 3600
DEFAULT_TIMEOUT = 30


def clamp_timeout(value: Any) -> int:
    """The model's ``timeout`` as whole seconds within [MIN_TIMEOUT, MAX_TIMEOUT]; missing/invalid -> the default.
    Checked before the process starts (``null`` or ``"abc"`` used to fail after the launch)."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    if math.isnan(seconds):
        return DEFAULT_TIMEOUT
    return int(min(max(seconds, MIN_TIMEOUT), MAX_TIMEOUT))


def path_fits_choice(choice: str, path: str) -> bool:
    """A leftover ``tools.shell_path`` (powershell.exe) must not be used for ``--shell bash``: the name of the
    executable has to belong to the chosen shell."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    is_ps = name.startswith(("powershell", "pwsh"))
    is_cmd = name.startswith("cmd")
    if choice == "powershell":
        return is_ps
    if choice == "cmd":
        return is_cmd
    return not (is_ps or is_cmd)
