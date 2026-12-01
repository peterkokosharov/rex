# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The copy-mode part of :class:`GuardClient` (kept out of ``guard/__init__.py``, which is at its line budget).

``copy`` holds the settings when the client runs in copy mode and is None in legacy mount mode.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from .copyin import CopySettings
from .sync import CopySession


class CopyClientMixin:
    """Settings, the session and the run arguments of a copy-mode guard."""

    copy: CopySettings | None = None
    _session: CopySession | None = None
    _name: str
    workspace: Any
    engine: str
    _resolve_image: Any  # a method of GuardClient

    def configure_copy(self, section: dict[str, Any]) -> None:
        """Read ``docker_guard.mode`` (default copy) and the copy numbers of the config section."""
        mode = str(section.get("mode", "copy")).strip().lower()
        if mode not in ("copy", "mount"):
            raise ValueError(f"docker_guard.mode must be copy or mount, not {mode!r}")
        self.copy = CopySettings.from_config(section) if mode == "copy" else None

    @property
    def container_name(self) -> str:
        return self._name

    @property
    def copy_session(self) -> CopySession | None:
        return self._session

    def _prepare_copy(self) -> None:
        """Once per session: copy the workspace into a fresh volume. A guard restart keeps the volume."""
        if self._session is not None or self.copy is None:
            return
        from ..config.paths import state_home
        session = CopySession(self.engine, Path(self.workspace), self.copy,
                              state_home() / "copy-sessions" / str(os.getpid()))
        session.prepare(self._resolve_image())
        self._session = session
        sys.stderr.write(f"ai-rex: copy mode: {session.files_copied} files, {session.bytes_copied} bytes copied "
                         f"into the volume {session.volume} in {session.copy_seconds:.1f}s; the container never "
                         "sees the host folder; changes come back at the end of each turn or with /sync\n")

    def _copy_run_args(self) -> list[str]:
        """``docker run`` arguments that replace the bind mount: the session volume, and the copy-mode switch."""
        session = self._session
        if session is None:
            raise RuntimeError("copy mode: the volume is not ready")
        return ["-v", f"{session.volume}:/workspace:rw", "-e", "GUARD_COPY=1"]
