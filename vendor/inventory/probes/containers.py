# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The "containers & VMs" section: container engines, WSL, VM tools, per OS.

Never starts a daemon, VM or distro, never pulls an image, no network. ``quick`` runs nothing at all
(install folders and the registry only). Podman machines are listed only with ``podman_machines``
(about a second); the inside of WSL distros only with ``wsl_inside`` and only for RUNNING distros.
"""

from __future__ import annotations

import json
import os

from ..catalog import by_name
from .env import Env
from .tools import probe_tools
from .wsl import inside_distro, wsl_facts

TOOL_NAMES = ("docker", "docker-compose", "podman", "nerdctl", "incus", "lxc", "virsh", "vagrant", "vboxmanage",
              "colima")
#: Install folders that prove a product is there (presence only; nothing is started).
WIN_PRODUCTS = {
    "docker-desktop": ("{ProgramFiles}/Docker/Docker/Docker Desktop.exe",),
    "rancher-desktop": ("{ProgramFiles}/Rancher Desktop", "{LOCALAPPDATA}/Programs/Rancher Desktop"),
    "virtualbox": ("{ProgramFiles}/Oracle/VirtualBox/VirtualBox.exe",),
    "vmware": ("{ProgramFiles(x86)}/VMware/VMware Workstation", "{ProgramFiles}/VMware/VMware Workstation"),
    "hyper-v": ("{SystemRoot}/System32/vmms.exe", "{SystemRoot}/System32/vmcompute.exe"),
}
MAC_PRODUCTS = {
    "docker-desktop": ("/Applications/Docker.app",), "orbstack": ("/Applications/OrbStack.app",),
    "rancher-desktop": ("/Applications/Rancher Desktop.app",), "podman-desktop": ("/Applications/Podman Desktop.app",),
}
LINUX_PATHS = {"kvm": "/dev/kvm", "docker-socket": "/var/run/docker.sock", "containerd-socket": "/run/containerd/containerd.sock",
               "libvirt-socket": "/var/run/libvirt/libvirt-sock"}


def _present(env: Env, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        expanded = env.expand(pattern)
        if expanded and (env.glob(expanded) or env.is_dir(expanded) or env.is_file(expanded)):
            return True
    return False


def _podman_machines(env: Env, tools: list[dict]) -> list[dict] | None:
    podman = next((t["path"] for t in tools if t["name"] == "podman" and t["found"]), None)
    if not podman:
        return None
    try:
        data = json.loads(env.runner([podman, "machine", "list", "--format", "json"], 5.0).stdout or "[]")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, list):
        return None
    return [{"name": str(m.get("Name", "")).rstrip("*"), "running": bool(m.get("Running")),
             "default": bool(m.get("Default")), "vm_type": m.get("VMType")} for m in data if isinstance(m, dict)]


def _windows(env: Env, quick: bool, wsl_inside: bool, machines: bool, tools: list[dict], out: dict) -> None:
    out["products"] = {name: _present(env, pats) for name, pats in WIN_PRODUCTS.items()}
    wsl = wsl_facts(env, quick=quick)
    out["wsl"] = wsl
    if wsl_inside and not quick and wsl:
        exe = (env.which_all("wsl") or [None])[0]
        out["inside_wsl"] = [inside_distro(env, exe, d["name"]) for d in wsl["distros"]
                             if exe and d.get("state") == "Running"]
    if machines and not quick:
        out["podman_machines"] = _podman_machines(env, tools)
    _wsl_podman_mismatch(out)


def _wsl_podman_mismatch(out: dict) -> None:
    """A ``podman-machine-*`` distro in WSL that podman itself does not list (a leftover)."""
    listed = out.get("podman_machines")
    if listed is None:
        return
    known = {m["name"] for m in listed}
    for distro in (out.get("wsl") or {}).get("distros", []):
        name = distro["name"]
        if name.startswith("podman-machine-") and name.removeprefix("podman-machine-") not in known and name not in known:
            out["findings"].append({"code": "wsl-podman-mismatch", "message":
                                    f"WSL lists '{name}' but `podman machine list` does not: a leftover that "
                                    "`podman machine start` cannot use"})


def _unix(env: Env, out: dict) -> None:
    if env.system == "darwin":
        out["products"] = {name: _present(env, pats) for name, pats in MAC_PRODUCTS.items()}
        return
    out["paths"] = {name: env.is_file(path) or env.is_dir(path) for name, path in LINUX_PATHS.items()}
    out["rootless"] = (os.geteuid() != 0) if hasattr(os, "geteuid") else None
    try:                         # group NAMES are never reported: only whether the user is in `docker`
        groups = env.runner(["id", "-nG"], 2.0).stdout.split()
        out["in_docker_group"] = "docker" in groups
    except Exception:  # noqa: BLE001
        out["in_docker_group"] = None


def containers_section(env: Env, tools: list[dict] | None = None, *, quick: bool = False,
                       wsl_inside: bool = False, podman_machines: bool = False) -> dict:
    """The section. ``tools`` are rows already probed by the snapshot; missing names are probed here."""
    have = {t["name"] for t in (tools or [])}
    rows = [t for t in (tools or []) if t["name"] in TOOL_NAMES]
    rows += probe_tools([s for n in TOOL_NAMES if n not in have and (s := by_name(n))], env, quick=quick)
    out: dict = {"system": env.system, "tools": [
        {k: t.get(k) for k in ("name", "found", "path", "version", "source", "error")} for t in rows if t["found"]],
        "missing": sorted({t["name"] for t in rows if not t["found"]}), "findings": []}
    try:
        if env.system == "windows":
            _windows(env, quick, wsl_inside, podman_machines, rows, out)
        else:
            _unix(env, out)
    except Exception as exc:  # noqa: BLE001 - a section never raises
        out["findings"].append({"code": "containers-probe-failed", "message": type(exc).__name__})
    return out
