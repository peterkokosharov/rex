# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""``snapshot()``: machine facts + tools + hosts + extra probes in one dict. Never raises."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Mapping

from .catalog import select
from .probes.env import Env
from .probes.containers import containers_section
from .probes.derived import browser_driver_findings, unmatched_tools_folders
from .probes.machine import Reader, machine_facts
from .probes.ports import port_checks
from .probes.user import environment_facts, language_facts
from .probes.runner import default_runner
from .probes.tools import DEADLINE_S, probe_tools

SCHEMA = "inventory-snapshot/1"


def utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def snapshot(*, tool_names: list[str] | None = None, tier: str | None = "P0", quick: bool = False,
             extra_probes: Mapping[str, Callable[[], dict]] | None = None, runner=None, which=None,
             clock: Callable[[], datetime] | None = None, ram_readers: Mapping[str, Reader] | None = None,
             disk_path=None, env: Env | None = None, deadline: float = DEADLINE_S, sections: bool = False,
             wsl_inside: bool = False, podman_machines: bool = False, ports: bool = False) -> dict:
    """Probe this machine.

    ``tool_names`` limits (or extends) the catalog rows; ``tier`` picks the catalog tier when no
    names are given; ``quick`` only looks things up and runs nothing. ``runner``, ``which`` (name ->
    path or None), ``clock``, ``env`` are the injection points for tests. Failures become
    ``warnings`` entries, never exceptions.

    ``sections`` adds the ``containers``, ``language`` and ``user_env`` sections; ``wsl_inside`` and
    ``podman_machines`` deepen the containers section; ``ports`` adds the loopback port check
    (Sonar on 127.0.0.1:9000). A section is ``None`` when its probe failed.
    """
    warnings: list[dict] = []
    try:
        now = (clock or (lambda: datetime.now(timezone.utc)))()
        checked_at = utc_iso(now)
    except Exception:  # noqa: BLE001
        checked_at = None
        warnings.append({"code": "clock-failed", "message": "clock failed"})
    snap: dict = {"schema": SCHEMA, "checked_at": checked_at, "quick": quick,
                  "machine": {}, "tools": [], "hosts": [], "extra": {}, "warnings": warnings}
    env = _env(runner, which, env)
    try:
        snap["machine"] = machine_facts(ram_readers=ram_readers, disk_path=disk_path)
    except Exception as exc:  # noqa: BLE001
        warnings.append({"code": "machine-probe-failed", "message": type(exc).__name__})
    try:
        snap["tools"] = probe_tools(select(tool_names, tier), env, quick=quick, deadline=deadline)
    except Exception as exc:  # noqa: BLE001
        warnings.append({"code": "tools-probe-failed", "message": type(exc).__name__})
    snap["hosts"] = [{"name": t["name"], "path": t["path"], "version": t["version"], "api_styles": None}
                     for t in snap["tools"] if t["category"] == "agent" and t["found"]]
    if sections:
        _sections(snap, env, quick, wsl_inside, podman_machines, ports)
    for name, probe in (extra_probes or {}).items():
        try:
            result = probe()
            snap["extra"][name] = result if isinstance(result, dict) else None
        except Exception as exc:  # noqa: BLE001
            snap["extra"][name] = None
            warnings.append({"code": "extra-probe-failed", "message": f"{name}: {type(exc).__name__}"})
    for tool in snap["tools"]:
        tool["checked_at"] = checked_at
    return snap


def _env(runner, which, env: Env | None) -> Env:
    if env is None:
        env = Env(runner=runner or default_runner)
    elif runner is not None:
        env.runner = runner
    if which is not None:
        env.which_all = lambda name: [p] if (p := which(name)) else []
    return env


def _sections(snap: dict, env: Env, quick: bool, wsl_inside: bool, podman_machines: bool, ports: bool) -> None:
    """The extra sections; each one is independent and never raises."""
    for name, call in (
            ("containers", lambda: containers_section(env, snap["tools"], quick=quick, wsl_inside=wsl_inside,
                                                      podman_machines=podman_machines)),
            ("language", lambda: language_facts(env)),
            ("user_env", lambda: environment_facts(env))):
        try:
            snap[name] = call()
        except Exception as exc:  # noqa: BLE001
            snap[name] = None
            snap["warnings"].append({"code": f"{name}-probe-failed", "message": type(exc).__name__})
    snap["warnings"] += browser_driver_findings(snap["tools"])
    try:
        snap["tools_folder"] = {"unmatched": unmatched_tools_folders(env, snap["tools"])}
    except Exception as exc:  # noqa: BLE001
        snap["tools_folder"] = None
        snap["warnings"].append({"code": "tools-folder-probe-failed", "message": type(exc).__name__})
    if ports:
        snap["ports"] = port_checks(env)
