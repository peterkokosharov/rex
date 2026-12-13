# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Plain-text views of a ``sysinfo.snapshot`` (UI-neutral, stdlib only): the grouped report of ``rex auto`` and
``rex sysinfo``, the "missing tools" lists and the values of the About box. Privacy: the caller passes a snapshot
already scrubbed of host name, user name and home path (``sysinfo.scrub``)."""

from __future__ import annotations

from typing import Optional

from . import sysinfo

#: (section name, title, tool categories or tags it shows). A tool lands in the first section that claims it.
GROUPS = (("runtimes", "runtimes", ("runtime",)), ("build", "build and packages", ("build", "pkgmgr", "test")),
          ("debug", "debug, profile, analysis", ("debug", "dap", "lsp", "profile", "trace", "coverage")),
          ("sonar", "Sonar", ()), ("browsers", "browsers and WebDriver", ()), ("ides", "IDEs", ("ide",)), ("vcs", "version control and shells", ("vcs", "shell")),
          ("containers", "containers and VMs", ("container",)), ("databases", "databases", ("db",)),
          ("agents", "agent hosts", ("agent",)))
EXTRA_SECTIONS = ("machine", "language", "environment", "backend", "findings", "missing")
_TAG_GROUPS = (("sonar", "sonar"), ("browser", "browsers"), ("driver", "browsers"))
SECTION_NAMES = tuple(name for name, _, _ in GROUPS) + EXTRA_SECTIONS


def _group_of(tool: dict) -> Optional[str]:
    for tag, group in _TAG_GROUPS:
        if tag in (tool.get("tags") or []):
            return group
    return next((name for name, _, cats in GROUPS if tool.get("category") in cats), "debug" if tool.get("category")
                == "analysis" else None)


def _tool_line(tool: dict) -> str:
    extra = " ".join(x for x in (tool.get("kind"), tool.get("vendor")) if x)
    return (f"  {tool['name']:<16} {tool.get('version') or '?':<14} {tool['path']}"
            + (f"  [{extra}]" if extra else "") + f"  ({tool.get('source') or '?'})")


def _machine_lines(snap: dict) -> list[str]:
    m = snap.get("machine") or {}
    ram = f"{m['ram_mb']} MB" if m.get("ram_mb") else "RAM unknown"
    return [f"machine:  {m.get('os')} {m.get('os_version') or ''} ({m.get('arch')}), {m.get('cores')} cores, {ram}, "
            f"disk free {m.get('disk_free_gb')} GB".replace("  ", " "),
            f"checked:  {snap.get('checked_at')} ({snap.get('depth', 'quick')} scan)"]


def _containers_lines(snap: dict) -> list[str]:
    c = snap.get("containers") or {}
    lines = []
    wsl = c.get("wsl")
    if wsl:
        lines.append(f"  wsl: version {wsl.get('version') or '?'}, default {wsl.get('default_distro') or '-'}")
        lines += [f"    {d['name']:<24} {d.get('state') or '?':<9} wsl{d.get('wsl_version') or '?'}"
                  for d in wsl["distros"]]
    for item in c.get("inside_wsl", []):
        names = ", ".join((f"{t['name']} {t['version'] or ''}".strip() + ("" if t["via"] == "linux" else " (windows)"))
                          for t in item["tools"])
        lines.append(f"    in {item['distro']}: {names}; docker socket {'yes' if item['docker_socket'] else 'no'}")
    for name, present in sorted((c.get("products") or {}).items()):
        if present:
            lines.append(f"  {name}: installed")
    lines += [f"  ! {f['message']}" for f in c.get("findings", [])]
    return lines


def _language_lines(snap: dict) -> list[str]:
    lang = snap.get("language") or {}
    if not lang:
        return []
    return [f"language: ui {lang.get('ui_language')}, locale {lang.get('user_locale')}, keyboards "
            f"{','.join(lang.get('keyboard_layouts') or []) or '-'}, console code page {lang.get('console_cp') or '-'}, "
            f"utf-8 output {'yes' if lang.get('stdout_utf8') else 'NO'}"] + [f"  ! {w}" for w in lang.get("warnings", [])]


def _environment_lines(snap: dict) -> list[str]:
    env = snap.get("user_env") or {}
    if not env:
        return []
    on = ", ".join(k for k, v in env["flags"].items() if v) or "-"
    size = f"{env['terminal_columns']}x{env['terminal_rows']}" if env.get("terminal_columns") else "?"
    return [f"user environment: {env['host']}, shell {env.get('shell_guess') or '?'}, colour {env['colour']}, "
            f"terminal {size}; {on}"]


def _backend_lines(snap: dict) -> list[str]:
    rex = snap.get("rex") or {}
    if not rex:
        return []
    cfg, back = rex["config"], rex["backend"]
    return [f"ai backend: {cfg['backend']} at {cfg['base_url']} is {'UP' if back['up'] else 'DOWN'} "
            f"(/health only), model {cfg['model']}"]


def _missing_lines(snap: dict) -> list[str]:
    lack = sysinfo.missing(snap)
    return ["missing tools (needed): " + (", ".join(lack["needed"]) or "none"),
            "missing tools (useful, not found): " + (", ".join(lack["useful"]) or "none")]


def _findings_lines(snap: dict) -> list[str]:
    lines = [f"  ! {w['message']}" for w in snap.get("warnings", []) if w.get("code", "").startswith("browser-")]
    unmatched = ((snap.get("tools_folder") or {}).get("unmatched")) or []
    if unmatched:
        lines.append("  ~/tools folders no catalog row accounts for: " + ", ".join(unmatched))
    return (["findings:"] + lines) if lines else []


def report_lines(snap: dict, section: Optional[str] = None) -> list[str]:
    """The report, grouped by category; ``section`` limits it to one of ``SECTION_NAMES``."""
    def want(name: str) -> bool:
        return section in (None, name)
    lines: list[str] = []
    if want("machine"):
        lines += _machine_lines(snap)
    found = [t for t in snap.get("tools", []) if t.get("found") and t.get("path")
             and not (t["name"] == "wsl-distro" and (snap.get("containers") or {}).get("wsl"))]  # shown as the wsl list
    for name, title, _ in GROUPS:
        if not want(name):
            continue
        rows = [t for t in found if _group_of(t) == name]
        extra = _containers_lines(snap) if name == "containers" else []
        if rows or extra:
            lines += [f"{title}:", *[_tool_line(t) for t in rows], *extra]
    for name, fn in (("language", _language_lines), ("environment", _environment_lines),
                     ("backend", _backend_lines), ("findings", _findings_lines), ("missing", _missing_lines)):
        if want(name):
            lines += fn(snap)
    for name, port in (snap.get("ports") or {}).items():
        if want("sonar"):
            lines.append(f"  port {name} {port['host']}:{port['port']}: {'listening' if port['listening'] else 'closed'}")
    return lines


def about_values(snap: dict, scans: dict, reply_language: Optional[str] = None) -> dict:
    """The values the About box shows (``menus.ABOUT_FIELDS`` keys), from a snapshot and ``sysinfo.last_scans``."""
    m, rex = snap.get("machine") or {}, snap.get("rex") or {}
    cfg, back = rex.get("config") or {}, rex.get("backend") or {}
    env = snap.get("user_env") or {}
    found = [t for t in snap.get("tools", []) if t.get("found")]
    full = scans.get("full")
    return {"version": rex.get("version", "?"),
            "machine": f"{m.get('os')} {m.get('os_version') or ''} ({m.get('arch')})".replace("  ", " "),
            "cpu_ram": f"{m.get('cores')} cores, {m.get('ram_mb') or '?'} MB RAM",
            "language": (snap.get("language") or {}).get("ui_language") or reply_language or "?",
            "environment": f"{env.get('host', '?')}, colour {env.get('colour', '?')}",
            "backend": f"{cfg.get('backend', '?')} {'up' if back.get('up') else 'down'}",
            "model": cfg.get("model", "?"),
            "tools": f"{len({t['name'] for t in found})} tools, {len(found)} installs",
            "last_full_scan": f"{full} (rex auto)" if full else "never: run rex auto"}


def about_lines(values: dict) -> list[str]:
    from .menus import ABOUT_FIELDS
    return [f"{label:<17} {values.get(key, '?')}" for label, key in ABOUT_FIELDS]
