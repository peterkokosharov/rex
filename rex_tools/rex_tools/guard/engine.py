# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Which container engine runs the guard: ``docker`` (default), ``podman``, or a full path (``docker_guard.engine``).

Podman on Windows/macOS needs a running ``podman machine``; :func:`ensure_engine_ready` starts a stopped one once.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any

DEFAULT_ENGINE = "docker"
_machine_checked: set[str] = set()


def engine_name(engine: str) -> str:
    """The short name of an engine for messages: ``docker``, ``podman`` or the executable's base name."""
    base = os.path.basename(engine.replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else (base or DEFAULT_ENGINE)


def configured_engine() -> str:
    """``docker_guard.engine`` of the current config (``docker`` when unset or the config cannot be read)."""
    try:
        from rex_tools.host import get_config
        value = get_config().get("docker_guard", {}).get("engine", DEFAULT_ENGINE)
    except Exception:
        return DEFAULT_ENGINE
    return value if isinstance(value, str) and value.strip() else DEFAULT_ENGINE


def engine_available(engine: str) -> bool:
    """True when ``engine`` (a command name or a full path to the executable) can be run."""
    if os.sep in engine or "/" in engine:
        return os.path.isfile(engine)
    return shutil.which(engine) is not None


def engine_problem(config: Any, available: bool | None = None) -> tuple[str | None, bool]:
    """``(message, explicit)`` (also explicit when ``docker_guard.read_only`` is set): ``message`` is None when the engine of ``config`` can be run (``available`` forces
    the answer, for tests), else why not. ``explicit`` is True when the user set ``docker_guard.engine`` (config
    file or ``AI_REX_DOCKER_GUARD__ENGINE``): the guard was asked for by name, so a missing engine is an error and
    never a reason to run the tools locally."""
    value = config.get("docker_guard.engine")
    explicit = isinstance(value, str) and bool(value.strip())
    engine = value if explicit else DEFAULT_ENGINE
    if engine_available(engine) if available is None else available:
        return None, explicit
    why = (f"the Docker guard engine {engine!r} (docker_guard.engine) was not found; install it, fix "
           "docker_guard.engine, or choose local tools explicitly with --local-tools")
    if config.get("docker_guard.read_only"):  # local tools do not enforce it: no silent fallback either
        return why + ". docker_guard.read_only is set, and local tools do not enforce it", True
    return why, explicit


def configured_name() -> str:
    """Short name of the configured engine, for hints and messages."""
    return engine_name(configured_engine())


def _machines(engine: str) -> list[dict[str, Any]]:
    try:
        r = subprocess.run([engine, "machine", "list", "--format", "json"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=30)
        data = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []


def ensure_engine_ready(engine: str) -> None:
    """Podman only: when it has machines and none runs, say so and run ``podman machine start`` once.

    Not needed (and silently skipped) for docker, for native Linux podman (no machines) and when listing fails.
    """
    if engine_name(engine) != "podman" or engine in _machine_checked:
        return
    _machine_checked.add(engine)
    machines = _machines(engine)
    if not machines or any(m.get("Running") or m.get("Starting") for m in machines):
        return
    sys.stderr.write("ai-rex: the podman machine is stopped; starting it with `podman machine start` (one moment)...\n")
    try:
        r = subprocess.run([engine, "machine", "start"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=300)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"the podman machine is stopped and `podman machine start` could not run: {e}") from None
    if r.returncode != 0:
        raise RuntimeError("the podman machine is stopped and `podman machine start` failed: "
                           + (r.stderr or r.stdout).strip()[:300])
