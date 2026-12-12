# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Which config file is in use: the system folder (Linux, when it holds config.yaml) before the user's folder.

The system folder (see ``SYSTEM_CONFIG_DIR``) is the place sandbox auto bash trusts (root-owned, docs/HOOKS.md);
when it exists it takes precedence, and the ``.env`` next to it is the one read. Otherwise nothing changes."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from . import paths

SYSTEM_CONFIG_DIR = Path("/etc") / "ai-rex"


def _folder(system: Path, platform: Optional[str]) -> Path:
    on_linux = (sys.platform if platform is None else platform).startswith("linux")
    return system if on_linux and (system / "config.yaml").is_file() else paths.config_dir()


def config_file(system: Path = SYSTEM_CONFIG_DIR, platform: Optional[str] = None) -> Path:
    """The ``config.yaml`` in use."""
    return _folder(system, platform) / "config.yaml"


def env_file(system: Path = SYSTEM_CONFIG_DIR, platform: Optional[str] = None) -> Path:
    """The ``.env`` next to the config file in use."""
    return _folder(system, platform) / ".env"
