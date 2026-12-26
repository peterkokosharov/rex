# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""The copy-mode part of :class:`GuardClient` (kept out of ``guard/__init__.py``, which is at its line budget).

Copy is the only mode: the container never gets a bind mount of the host folder. ``docker_guard.mode = mount`` (the
removed legacy mode) is refused with an error that names the change.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from rex_tools.boolean import parse_bool
from .copyin import CopySettings
from .copyvol import STATE_DIR
from .sync import CopySession


class CopyClientMixin:
    """Settings, the session and the run arguments of a copy-mode guard."""

    copy: CopySettings = CopySettings()
    _session: CopySession | None = None
    _name: str
    workspace: Any
    engine: str
    network_mode: str
    allowed_domains: str
    _resolve_image: Any  # a method of GuardClient

    def refuse_weaker(self, config: Any) -> None:
        """One guard serves every agent of the process and the first configuration made it: a caller that asks for
        more restriction than it has gets an error, never the weaker guard."""
        section = config.get("docker_guard", {}) or {}
        asked, has = CopySettings.from_config(section), self.copy
        offline = ("network" in section or "network_mode" in section) and not (
            parse_bool(section.get("network"), "docker_guard.network") or section.get("network_mode", "none") != "none")
        checks = {
            "read_only": any(not any(f"{p}/".startswith(f"{r}/") for r in has.read_only) for p in asked.read_only)
            or any(asked.is_read_only(e) and not has.is_read_only(e) for e in has.read_only_except),
            "engine": str(section.get("engine") or self.engine) != self.engine,
            "network": offline and self.network_mode != "none",
            "allowed_domains": section.get("allowed_domains", "") not in ("", self.allowed_domains),
        }
        weaker = [name for name, bad in checks.items() if bad]
        if weaker:
            raise RuntimeError(f"the guard of this process runs with weaker docker_guard settings ({', '.join(weaker)}) "
                               "than this agent asks for; give every agent the same docker_guard section")

    def configure_copy(self, section: dict[str, Any]) -> None:
        """Read ``docker_guard.mode`` (copy, the default and only mode) and the copy numbers of the config section."""
        mode = str(section.get("mode", "copy")).strip().lower()
        if mode == "mount":
            raise ValueError("docker_guard.mode = mount was removed: the container no longer mounts the host "
                             "workspace, it works on a copy and rex syncs validated changes back. Delete the "
                             "setting or set docker_guard.mode = copy (see docs/guard-docker.md)")
        if mode != "copy":
            raise ValueError(f"docker_guard.mode must be copy, not {mode!r}")
        self.copy = CopySettings.from_config(section)

    @property
    def container_name(self) -> str:
        return self._name

    @property
    def copy_session(self) -> CopySession | None:
        return self._session

    def _prepare_copy(self) -> None:
        """Once per session: copy the workspace into a fresh volume. A guard restart keeps the volume."""
        if self._session is not None:
            return
        from rex_tools.host import state_home
        session = CopySession(self.engine, Path(self.workspace), self.copy,
                              state_home() / "copy-sessions" / str(os.getpid()))
        session.prepare(self._resolve_image())
        self._session = session
        sys.stderr.write(f"ai-rex: copy mode: {session.files_copied} files, {session.bytes_copied} bytes copied "
                         f"into the volume {session.volume} in {session.copy_seconds:.1f}s; the container never "
                         "sees the host folder; changes come back at the end of each turn or with /sync\n")

    def _copy_run_args(self) -> list[str]:
        """``docker run`` arguments: the session volume at /workspace, the state volume (manifest) beside it. The
        container sees no host folder. ``GUARD_COPY_FIRST``: only the first container of the session may start
        without a manifest (a missing one later means the state is lost: sync stops with an error)."""
        session = self._session
        if session is None:
            raise RuntimeError("copy mode: the volume is not ready")
        return ["-v", f"{session.volume}:/workspace:rw", "-v", f"{session.state_volume}:{STATE_DIR}:rw",
                "-e", "GUARD_COPY=1", "-e", f"GUARD_COPY_FIRST={0 if session.seeded else 1}"]
