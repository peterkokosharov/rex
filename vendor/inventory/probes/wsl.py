# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""WSL on Windows: the distro list (``wsl -l -v``, UTF-16 text decoded by the runner) and, only for
distros that are ALREADY running, a read-only tool probe. A stopped distro is never started."""

from __future__ import annotations

import re

from .env import Env

#: Tools read inside a running distro. A binary reached through ``/mnt/`` is a Windows (or Docker
#: Desktop) binary: it is reported as such and never run. Maven is read from its lib jar name.
INSIDE_SCRIPT = r"""for t in docker podman nerdctl python3 java mvn git; do
 p=$(command -v $t 2>/dev/null) || continue
 case "$p" in /mnt/*) echo "$t|$p|mnt|"; continue;; esac
 case $t in
  java) v=$(java -version 2>&1 | head -n 1);;
  mvn) v=$(ls "$(dirname "$(dirname "$(readlink -f "$p")")")"/lib/maven-core-*.jar 2>/dev/null | head -n 1);;
  *) v=$($p --version 2>&1 | head -n 1);;
 esac
 echo "$t|$p|lin|$v"
done
if [ -S /var/run/docker.sock ]; then echo "docker-socket|yes"; else echo "docker-socket|no"; fi
if [ -x /usr/bin/dockerd ]; then echo "dockerd|yes"; else echo "dockerd|no"; fi"""
INSIDE_TIMEOUT = 8.0
_VERSION = re.compile(r"(\d+(?:\.\d+)+)")


def parse_wsl_list(text: str) -> list[dict]:
    """Rows of ``wsl -l -v``: ``{name, state, wsl_version, default}``. Header and blank lines are skipped."""
    rows = []
    for line in text.replace("\r", "").splitlines():
        if not line.strip() or re.match(r"^\s*NAME\s+STATE", line):
            continue
        default = line.lstrip().startswith("*")
        parts = line.replace("*", " ", 1).split()
        if len(parts) >= 3 and parts[-1].isdigit():
            rows.append({"name": parts[0], "state": parts[1], "wsl_version": int(parts[-1]), "default": default})
    return rows


def wsl_facts(env: Env, *, quick: bool) -> dict | None:
    """WSL installed? version, default distro, every distro with its state. None when there is no ``wsl``."""
    exe = (env.which_all("wsl") or [None])[0]
    registry = list(dict.fromkeys(      # HKCU is read in two registry views: the same distro twice
        v.get("DistributionName") for v in env.registry(r"Software\Microsoft\Windows\CurrentVersion\Lxss\*")
        if v.get("DistributionName")))
    out: dict = {"installed": bool(exe) or bool(registry), "version": None, "default_distro": None,
                 "distros": [], "source": "registry" if quick else "wsl.exe"}
    if quick or not exe:
        out["distros"] = [{"name": n, "state": None, "wsl_version": None, "default": False} for n in registry]
        return out if out["installed"] else None
    try:
        out["distros"] = parse_wsl_list(env.runner([exe, "-l", "-v"], 4.0).stdout)
        text = env.runner([exe, "--version"], 4.0).stdout
        match = re.search(r"WSL[^\n:]*:\s*(\d+(?:\.\d+)+)", text) or _VERSION.search(text)
        out["version"] = match.group(1) if match else None
    except Exception:  # noqa: BLE001 - listing is best effort
        out["error"] = "wsl-query-failed"
    out["default_distro"] = next((d["name"] for d in out["distros"] if d["default"]), None)
    return out


def inside_distro(env: Env, wsl_exe: str, distro: str) -> dict:
    """Quick probe of one RUNNING distro. Never raises; a failure is an ``error`` entry."""
    result: dict = {"distro": distro, "tools": [], "docker_socket": None, "dockerd": None, "error": None}
    try:
        text = env.runner([wsl_exe, "-d", distro, "--", "sh", "-c", INSIDE_SCRIPT], INSIDE_TIMEOUT).stdout
    except Exception as exc:  # noqa: BLE001
        result["error"] = type(exc).__name__
        return result
    for line in text.replace("\r", "").splitlines():
        parts = line.split("|")
        if parts[0] in ("docker-socket", "dockerd") and len(parts) >= 2:
            result[parts[0].replace("-", "_")] = parts[1] == "yes"
        elif len(parts) >= 3 and parts[2] in ("lin", "mnt"):
            version = _VERSION.search(parts[3] if len(parts) > 3 else "")
            result["tools"].append({"name": parts[0], "path": parts[1],
                                    "via": "windows-mnt-c" if parts[2] == "mnt" else "linux",
                                    "version": version.group(1) if version else None})
    return result
