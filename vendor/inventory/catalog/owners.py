# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Who owns an install (version manager, package manager, IDE), guessed from its path only."""

from __future__ import annotations

import re

#: (regex on the lower-case path with ``/`` separators, owner name). First match wins.
OWNERS: tuple[tuple[str, str], ...] = (
    (r"/\.pyenv/", "pyenv"), (r"/\.sdkman/", "sdkman"), (r"/\.jdks/", "jdks"),
    (r"/\.nvm/|/nvm/v\d", "nvm"), (r"/scoop/", "scoop"), (r"/chocolatey/", "choco"),
    (r"/homebrew/|/cellar/|/opt/homebrew/", "brew"), (r"/\.cargo/|/\.rustup/", "rustup"),
    (r"/uv/python/", "uv"), (r"/jetbrains/toolbox/", "jetbrains-toolbox"),
    (r"/windowsapps/", "store"), (r"/snap/", "snap"), (r"/\.asdf/|/mise/", "asdf-mise"),
    (r"/tools/", "portable"), (r"^/usr/(bin|lib|sbin)/", "os"),
)

#: Paths that are shims or aliases, not installs: recorded with the flag ``shim``.
SHIMS = re.compile(r"/javapath/|/shims/|/etc/alternatives/|/windowsapps/|/common files/oracle/java/")


def owner_of(path: str) -> str | None:
    low = path.lower().replace("\\", "/")
    for pattern, name in OWNERS:
        if re.search(pattern, low):
            return name
    return None


def is_shim(path: str) -> bool:
    return bool(SHIMS.search(path.lower().replace("\\", "/")))
