# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Symlink-resolved path subjects for deny/ask matching (review 2026-11-30 #13).

A symlink in the workspace (``link -> secrets``, made by an allowed ``ln -s``) must not get past
``fileops(read:secrets/**)``: deny and ask rules see the resolved path as well as the written one."""

from __future__ import annotations

import os

from .path_norm import normalize_path


def real_alternatives(tool: str, subjects: list[str], workspace: str) -> list[str]:
    """Extra subjects (same shape as ``subjects``) for the realpath of a fileops / edit path, if it differs."""
    if tool not in ("fileops", "edit") or not subjects:
        return []
    op, sep, path = subjects[0].partition(":") if tool == "fileops" else ("", "", subjects[0])
    try:
        ws = os.path.realpath(workspace or ".")
        absolute = path if os.path.isabs(path) or (len(path) > 1 and path[1] == ":") else os.path.join(ws, path)
        real = normalize_path(os.path.realpath(absolute), ws)
    except (OSError, ValueError):
        return []
    if real == path:
        return []
    return [f"{op}:{real}" if tool == "fileops" else real]
