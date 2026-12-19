# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Plain-text output: aligned tables and the discover report."""

from __future__ import annotations

import json


def table(columns: list[str], rows: list[list], max_width: int = 60) -> str:
    def cell(value) -> str:
        text = "" if value is None else " ".join(str(value).split())
        return text if len(text) <= max_width else text[: max_width - 3] + "..."

    cells = [[cell(v) for v in row] for row in rows]
    widths = [max([len(c)] + [len(r[i]) for r in cells]) for i, c in enumerate(columns)]
    lines = [" | ".join(c.ljust(widths[i]) for i, c in enumerate(columns)).rstrip(),
             "-+-".join("-" * w for w in widths)]
    lines += [" | ".join(t.ljust(widths[i]) for i, t in enumerate(r)).rstrip() for r in cells]
    return "\n".join(lines)


def dict_rows(rows: list[dict]) -> str:
    if not rows:
        return "(no rows)"
    names = list(rows[0])
    return table(names, [[r.get(n) for n in names] for r in rows])


def one_row(row: dict) -> str:
    return "\n".join(f"{k} = {json.dumps(v) if v is not None else 'NULL'}" for k, v in row.items())


def discover_report(snap: dict) -> str:
    machine = snap.get("machine") or {}
    ram = machine.get("ram_mb")
    lines = [
        f"machine:   {machine.get('os')} {machine.get('os_version') or ''} ({machine.get('arch')}), "
        f"{machine.get('cores')} cores, {f'{ram} MB' if ram else 'RAM unknown'} RAM, "
        f"disk free {machine.get('disk_free_gb')} GB".replace("  ", " "),
        f"python:    {machine.get('python')}  {machine.get('python_path') or ''}".rstrip(),
        f"checked:   {snap.get('checked_at')}" + ("  (quick: nothing was run)" if snap.get("quick") else ""),
        "tools:",
    ]
    found = [t for t in snap.get("tools", []) if t["found"]]
    missing = sorted({t["name"] for t in snap.get("tools", []) if not t["found"]})
    for tool in found:
        extra = " ".join(x for x in (tool.get("kind"), tool.get("vendor")) if x)
        flags = ",".join(f for f in tool.get("flags", []) if f in ("default", "shim", "PATH") or f.startswith("env:"))
        lines.append(f"  {tool['name']:<14} {tool.get('version') or '?':<14} {tool['path']}"
                     + (f"  [{extra}]" if extra else "") + (f"  ({flags})" if flags else "")
                     + (f"  !{tool['error']}" if tool.get("error") else ""))
    if missing:
        lines.append("  not found: " + ", ".join(missing))
    lines += _sections(snap)
    return "\n".join(lines)


def _sections(snap: dict) -> list[str]:
    out: list[str] = []
    wsl = (snap.get("containers") or {}).get("wsl")
    if wsl:
        out.append(f"wsl:       version {wsl.get('version') or '?'}, default {wsl.get('default_distro') or '-'}")
        out += [f"  {d['name']:<24} {d.get('state') or '?':<9} wsl{d.get('wsl_version') or '?'}" for d in wsl["distros"]]
    for item in (snap.get("containers") or {}).get("inside_wsl", []):
        names = ", ".join(f"{t['name']} {t['version'] or ''}".strip() + (" (windows)" if t["via"] != "linux" else "")
                          for t in item["tools"])
        out.append(f"  in {item['distro']}: {names}; docker socket {'yes' if item['docker_socket'] else 'no'}")
    for finding in (snap.get("containers") or {}).get("findings", []):
        out.append(f"  ! {finding['message']}")
    lang = snap.get("language")
    if lang:
        out.append(f"language:  ui {lang.get('ui_language')}, locale {lang.get('user_locale')}, keyboards "
                   f"{','.join(lang.get('keyboard_layouts') or []) or '-'}, utf-8 stdout "
                   f"{'yes' if lang.get('stdout_utf8') else 'no'}")
    user_env = snap.get("user_env")
    if user_env:
        on = [k for k, v in user_env["flags"].items() if v]
        out.append(f"user env:  {user_env['host']}, colour {user_env['colour']}"
                   + (f", {', '.join(on)}" if on else ""))
    for name, port in (snap.get("ports") or {}).items():
        out.append(f"port:      {name} {port['host']}:{port['port']} {'listening' if port['listening'] else 'closed'}")
    return out
