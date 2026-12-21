# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The git tool's ``files`` argument at the gate (7j): a path outside the workspace is denied before the tool runs."""

from __future__ import annotations

from typing import Any

from ..git import path_escapes


def escaping_file(args: Any) -> str | None:
    """The first ``files`` entry that is absolute, ``~`` or climbs out of the workspace, else None."""
    files = args.get("files") if isinstance(args, dict) else None
    for f in [files] if isinstance(files, str) else (files if isinstance(files, list) else []):
        if isinstance(f, str) and path_escapes(f):
            return f
    return None
