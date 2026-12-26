# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License
"""The owner-chosen bypass of permission questions (``--dangerously-skip-permissions``).

With ``cli.skip_permissions`` on (flag, env ``AI_REX_CLI__SKIP_PERMISSIONS`` or a config file) and local tools, the
gate turns every ASK into an ALLOW. It never touches a DENY: user and profile deny rules, hook denies, the refusal of
git remote operations and of git config injection, writes into ``.git``, the protected allow-buffer folder and the
tools' own workspace confinement all stay. Each auto-allowed call is appended to ``skip-permissions-audit.jsonl`` in
the state folder (or ``permissions.audit_file``): one line, tool and clipped, masked target.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from rexlib.textmask import mask_text
from rex_tools.boolean import parse_bool

KEY = "cli.skip_permissions"
AUDIT_KEY = "permissions.audit_file"
AUDIT_NAME = "skip-permissions-audit.jsonl"
FLAG = "--dangerously-skip-permissions"
BANNER = "permissions OFF: commands and writes run without asking (--dangerously-skip-permissions)"
NEEDS_LOCAL = (f"{FLAG} is only valid together with --local-tools (or --unsafe-local-tools, "
               "AI_REX_CLI__UNSAFE_LOCAL_TOOLS=true): in guard mode the container is the boundary, and the "
               "automatic no-Docker fallback to local tools does not count")
CLIP = 200


def requested(config: Any) -> bool:
    """True when the setting is on; a value that is not a boolean counts as off (the safe side)."""
    if config is None:
        return False
    try:
        return parse_bool(config.get(KEY), KEY)
    except ValueError:
        return False


def banner(color: bool = False) -> str:
    return f"\033[1;31m{BANNER}\033[0m" if color else BANNER


_announced = False


def announce(stream: Any = None, force: bool = False) -> None:
    """The loud start line, on stderr (stdout may belong to a protocol); once per process unless ``force``."""
    global _announced
    if _announced and not force:
        return
    _announced = True
    out = stream or sys.stderr
    out.write(banner(bool(getattr(out, "isatty", lambda: False)()) and "NO_COLOR" not in os.environ) + "\n")


def audit_file(config: Any) -> Path:
    explicit = config.get(AUDIT_KEY) if config is not None else None
    if explicit:
        return Path(str(explicit)).expanduser()
    from rex_tools.host import state_home
    return state_home() / AUDIT_NAME


def clip_target(summary: str) -> str:
    """One line, secrets masked, cut at CLIP characters."""
    line = " ".join(mask_text(str(summary)).split())
    return line if len(line) <= CLIP else line[:CLIP] + "..."


def _private_file(path: Path) -> None:
    """On POSIX the audit file is created owner-only (0600): it holds commands and paths."""
    if os.name != "posix":
        return
    if path.exists():
        if path.stat().st_mode & 0o077:
            path.chmod(0o600)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600))


def log_auto_allowed(config: Any, tool: str, summary: str) -> None:
    """Append the audit line; a failing log never blocks the call (the banner already says the gate is open)."""
    from rex_tools.host import AuditLogger
    try:
        _private_file(audit_file(config))
        AuditLogger(audit_file(config)).log("auto_allowed", f"tool:{tool}", "success",
                                            details={"tool": tool, "target": clip_target(summary)})
    except OSError as exc:
        sys.stderr.write(f"ai-rex: skip-permissions audit not written: {exc}\n")


def warn_read_only_local(config: Any) -> None:
    """Local tools write the host directly: a ``docker_guard.read_only`` list protects nothing there, so say it."""
    if config.get("cli.unsafe_local_tools") and config.get("docker_guard.read_only"):
        sys.stderr.write("WARNING: docker_guard.read_only is not enforced with local tools.\n")


def add_flag(parser: Any) -> None:
    parser.add_argument(FLAG, action="store_true", dest="skip_permissions",
                        help="With --local-tools only: never ask, allow every ask (deny rules and built-in "
                             "refusals stay); dangerous, trusted workspaces only")


def explicit_local_tools(config: Any, args: Any, fallback: bool = False) -> bool:
    """Local tools asked for by name (flag, env or config value); the Docker-less fallback (``fallback``: it was
    taken, ``apply_tool_mode`` returned its note) never counts. The flag and the env-only setting agree."""
    flag = bool(getattr(args, "unsafe_local_tools", False))
    return flag or (config.get("cli.unsafe_local_tools") is True and not fallback)


def apply(config: Any, args: Any, usage_error: type[Exception], fallback: bool = False) -> None:
    """The flag (it wins) or ``cli.skip_permissions``: valid only with local tools, else ``usage_error``; then the
    banner on stderr (stdout may be a protocol). Off stays off, also for a bad value."""
    flag = bool(getattr(args, "skip_permissions", False))
    if flag:
        config.set(KEY, True)
    on = requested(config)
    config.set(KEY, on)
    if on:
        if not explicit_local_tools(config, args, fallback):
            raise usage_error(NEEDS_LOCAL)
        announce()


def status_line(config: Any) -> str:
    """The banner for ``--show-config`` and the doctor reports, or "" when permissions are on."""
    return BANNER if requested(config) else ""
