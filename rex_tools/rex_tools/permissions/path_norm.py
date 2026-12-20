# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Path normalisation for permission rules (split out of ``rules.py``; ``rules`` re-exports the names)."""

from __future__ import annotations

import os
import posixpath
import re

_DRIVE = re.compile(r"^[A-Za-z]:/")


def _norm(path: str) -> str:
    p = path.replace("\\", "/")
    drive = ""
    if _DRIVE.match(p):
        drive, p = p[:2], p[2:]
    p = posixpath.normpath(p) if p else "."
    if p.startswith("//"):
        p = "/" + p.lstrip("/")
    return drive + p


def _is_abs(p: str) -> bool:
    return p.startswith("/") or bool(_DRIVE.match(p))


def normalize_path(path: str, workspace: str) -> str:
    """Normalise ``path`` for matching: workspace-relative posix, else absolute posix."""
    ws = _norm(workspace or ".")
    p = path.replace("\\", "/") if path else "."
    p = _norm(p if _is_abs(p) else ws.rstrip("/") + "/" + p)
    cmp_p, cmp_ws = (p.lower(), ws.lower()) if os.name == "nt" else (p, ws)
    if cmp_p == cmp_ws:
        return "."
    prefix = cmp_ws.rstrip("/") + "/"
    if cmp_p.startswith(prefix):
        return p[len(prefix):]
    return p
