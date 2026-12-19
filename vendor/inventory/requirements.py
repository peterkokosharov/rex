# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""``check(snap, requirements)``: a snapshot against a requirements dict -> findings.

requirements: ``{os: [..], min_ram_gb, min_cores, min_disk_free_gb,
tools: {name: {min_version, purpose, optional}}}``. A missing required tool is a FAIL, a missing
optional one a WARN.
"""

from __future__ import annotations

from .findings import Finding
from .versions import version_at_least

OS_ALIASES = {"macos": "darwin", "osx": "darwin", "win": "windows", "win32": "windows"}


def _os_ok(actual: str | None, wanted: list[str]) -> bool:
    norm = lambda s: OS_ALIASES.get(s.lower(), s.lower())  # noqa: E731
    return norm(actual or "") in {norm(w) for w in wanted}


def _number(found, minimum, code: str, label: str, unit: str) -> Finding | None:
    if minimum is None:
        return None
    if found is None:
        return Finding("warn", f"{code}-unknown", f"{label} could not be read (need {minimum} {unit})")
    if found < minimum:
        return Finding("fail", code, f"{label} is {found:g} {unit}, need {minimum:g}")
    return None


def check(snap: dict, requirements: dict) -> list[Finding]:
    out: list[Finding] = []
    machine = snap.get("machine") or {}
    if requirements.get("os") and not _os_ok(machine.get("os"), requirements["os"]):
        out.append(Finding("fail", "os-unsupported",
                           f"OS is {machine.get('os')}, need one of {', '.join(requirements['os'])}"))
    ram = machine.get("ram_mb")
    checks = (
        (ram / 1024 if ram else None, requirements.get("min_ram_gb"), "ram-low", "RAM", "GB"),
        (machine.get("cores"), requirements.get("min_cores"), "cores-low", "cores", "cores"),
        (machine.get("disk_free_gb"), requirements.get("min_disk_free_gb"), "disk-low", "free disk", "GB"),
    )
    out += [f for f in (_number(*c) for c in checks) if f]
    by_name: dict[str, list[dict]] = {}
    for tool in snap.get("tools", []):
        if tool.get("found"):
            by_name.setdefault(tool["name"], []).append(tool)
    for name, rule in (requirements.get("tools") or {}).items():
        out += _tool_findings(name, rule or {}, by_name.get(name, []))
    return out


def _tool_findings(name: str, rule: dict, installs: list[dict]) -> list[Finding]:
    purpose = f" ({rule['purpose']})" if rule.get("purpose") else ""
    if not installs:
        severity = "warn" if rule.get("optional") else "fail"
        return [Finding(severity, "tool-missing", f"{name} not found{purpose}")]
    minimum = rule.get("min_version")
    if minimum and not any(version_at_least(t.get("version"), minimum) for t in installs):
        best = max((t.get("version") or "?" for t in installs))
        return [Finding("fail", "tool-old", f"{name} {best} found, need >= {minimum}{purpose}")]
    return []
