# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Where rex keeps things (UI-neutral, stdlib only): the install folder, the state folder, the inventory database."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional

INSTALL_MARKER = ".ai-rex-install"
DB_NAME = "inventory.db"


def install_dir() -> Optional[Path]:
    """The portable install folder this code runs from (it holds ``.ai-rex-install``), or None (a checkout)."""
    for parent in list(Path(__file__).resolve().parents)[:7]:
        if (parent / INSTALL_MARKER).is_file():
            return parent
    return None


def state_dir(environ: Optional[Mapping[str, str]] = None) -> Path:
    """rex's state folder: ``AI_REX_STATE_DIR``, else ``<install>/state``, else ``~/.config/ai-rex``."""
    env = os.environ if environ is None else environ
    if env.get("AI_REX_STATE_DIR"):
        return Path(env["AI_REX_STATE_DIR"]).expanduser()
    install = install_dir()
    return install / "state" if install else Path.home() / ".config" / "ai-rex"


def db_path(environ: Optional[Mapping[str, str]] = None) -> Path:
    """The inventory database (never inside a repository)."""
    return state_dir(environ) / DB_NAME
