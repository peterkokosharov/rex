# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``Config``: everything a ``Runtime`` needs, as plain values (no file is read here)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class ConfigError(ValueError):
    """A bad config, profile or database (the message never contains a key)."""


@dataclass(frozen=True)
class Config:
    """``port`` is the port of the model gateway on 127.0.0.1 (kiko: 4000); ``base_url`` wins over it.

    ``api_key_env`` names the environment variable holding the key (never the key itself). ``db`` is the runtime's
    own rexlib SQLite store (``None`` = nothing kept on disk). ``profile`` is a built-in role name or a ``.toml``
    path. ``session`` is the session id under which turns are stored. ``banner`` prints one start line.
    """

    model: str = "sonnet"
    port: int = 4000
    base_url: Optional[str] = None
    api_key_env: Optional[str] = None
    db: "str | os.PathLike[str] | None" = None
    profile: "str | os.PathLike[str] | None" = None
    session: str = "default"
    banner: bool = False
    name: str = "rex"

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip():
            raise ConfigError("model must be a non-empty string")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 0 < self.port < 65536:
            raise ConfigError(f"port must be 1..65535, got {self.port!r}")
        if not isinstance(self.session, str) or not self.session:
            raise ConfigError("session must be a non-empty string")

    def db_path(self) -> Optional[Path]:
        """The database file as an absolute path (``~`` expanded), or None."""
        return None if self.db is None else Path(self.db).expanduser().resolve()

    def api_key(self) -> Optional[str]:
        """The key from the variable ``api_key_env``; ConfigError when that variable is not set."""
        if not self.api_key_env:
            return None
        value = os.environ.get(self.api_key_env)
        if not value:
            raise ConfigError(f"api_key_env: the variable {self.api_key_env} is not set")
        return value
