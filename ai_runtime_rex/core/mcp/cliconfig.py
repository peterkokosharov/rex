# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""MCP servers from the ``ai-rex`` command line, the environment and ``mcpServers`` JSON files.

Order (later wins per server name): servers already in the config, ``AI_REX_MCP_CONFIG`` files (a list separated by
``os.pathsep``), ``--mcp-config`` files, ``--mcp NAME=COMMAND`` inline servers. ``--no-mcp`` drops all of them.
The result is written to ``mcp.servers`` (the section ``load_mcp_tools`` reads); ``--mcp-allow`` adds allow rules.

File format (the one Claude Code and other clients use)::

    {"mcpServers": {"name": {"command": "prog", "args": ["a"], "env": {"K": "v"}},
                    "web":  {"type": "http", "url": "https://host/mcp", "headers": {"Authorization": "..."}}}}

``${VAR}`` and ``${VAR:-default}`` inside strings are expanded from the environment (an unset ``${VAR}`` without a
default becomes "" with one warning on stderr). Nothing runs through a shell.

Server names: letters, digits, '-' and '_', but no '__' and no '_' at either end, so ``mcp__<server>__<tool>`` splits
one way only (an allow rule for server ``x`` must never cover a server ``x_``).

``--mcp-trust-readonly`` sets ``mcp.trust_readonly`` (default false): only then may the agent loop run tools that a
server itself annotates ``readOnlyHint`` without asking.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Mapping, Sequence
from typing import Any

from rex_mcp import McpConfigError, parse_file, valid_server_name

_MCP_SERVERS_KEY = "mcp.servers"

ENV_CONFIG = "AI_REX_MCP_CONFIG"
ENV_STARTUP = "AI_REX_MCP_STARTUP_TIMEOUT"
_QUOTES = "\"'"


def add_cli_flags(parser: Any) -> None:
    """Add the flags this module owns beyond the existing --mcp* ones (for runtime.__main__)."""
    parser.add_argument("--mcp-trust-readonly", action="store_true", dest="mcp_trust_readonly",
                        help="Run MCP tools that their server annotates readOnlyHint without asking "
                             "(the server's own claim; off by default)")


def split_command(text: str) -> list[str]:
    """Split a command line into words without a shell (quotes and, on POSIX, backslashes are honoured)."""
    try:
        words = shlex.split(text, posix=(os.name != "nt"))
    except ValueError as exc:
        raise McpConfigError(f"cannot parse command {text!r}: {exc}") from exc
    if os.name == "nt":  # non-POSIX mode keeps the quotes: strip one matching pair per word
        words = [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in _QUOTES else w for w in words]
    return words


def parse_inline(spec: str) -> tuple[str, dict[str, Any]]:
    """``NAME=COMMAND ARGS...`` or ``NAME=https://host/mcp`` -> (name, raw server dict)."""
    name, sep, rest = spec.partition("=")
    name, rest = name.strip(), rest.strip()
    if not sep or not name or not rest:
        raise McpConfigError(f"--mcp expects NAME=COMMAND [ARGS...], got {spec!r}")
    if not valid_server_name(name):
        raise McpConfigError(f"--mcp: bad server name {name!r} (letters, digits, '-' and single '_' inside only)")
    if re.match(r"^https?://\S+$", rest, re.IGNORECASE):
        return name, {"type": "http", "url": rest}
    words = split_command(rest)
    if not words:
        raise McpConfigError(f"--mcp {name}: empty command")
    return name, {"command": words}


def env_paths(environ: Mapping[str, str] | None = None) -> list[str]:
    raw = (os.environ if environ is None else environ).get(ENV_CONFIG, "")
    return [p for p in raw.split(os.pathsep) if p.strip()]


def allow_rule(pattern: str) -> str:
    """``server__tool``, ``server`` or ``mcp__server__tool*`` -> a rule on the full tool name."""
    p = pattern.strip()
    if not p:
        raise McpConfigError("--mcp-allow: empty pattern")
    if not p.startswith("mcp__"):
        p = "mcp__" + p
    server, sep, _tool = p[len("mcp__"):].partition("__")
    if not sep and not p.endswith("*"):
        p += "__*"  # a bare server name allows all of its tools
    # The server part must be a valid name (a glob only when it is the whole rest, e.g. mcp__*): with names
    # that cannot start or end with '_', mcp__x__* never matches a tool of another server such as "x_".
    if not (valid_server_name(server) or server == "*" or (server.endswith("*") and valid_server_name(server[:-1]))):
        raise McpConfigError(f"--mcp-allow: bad server name in {pattern!r} "
                             "(letters, digits, '-' and single '_' inside only)")
    return p


def _collect_servers(config: Any, env: Mapping[str, str], mcp_configs: Sequence[str], inline: Sequence[str],
                     warn: Any) -> dict[str, Any]:
    """The servers of the config, then the environment's files (warn only), ``--mcp-config``, ``--mcp``."""
    warned: set[str] = set()
    existing = config.get(_MCP_SERVERS_KEY, {})
    servers: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    for path in env_paths(env):
        try:
            servers.update(parse_file(path, env, warn, warned))
        except McpConfigError as exc:
            if warn:
                warn(f"ai-rex: {ENV_CONFIG}: {exc}")
    for path in mcp_configs:
        servers.update(parse_file(path, env, warn, warned))
    for spec in inline:
        name, raw = parse_inline(spec)
        servers[name] = raw
    return servers


def _default_startup_timeout(servers: dict[str, Any], env: Mapping[str, str]) -> None:
    """``ENV_STARTUP`` seconds (if a number above 0) for every server without its own startup timeout."""
    startup = env.get(ENV_STARTUP)
    if not startup:
        return
    try:
        value = float(startup)
    except ValueError:
        value = 0.0
    if value > 0:
        for raw in servers.values():
            if isinstance(raw, dict):
                raw.setdefault("startup_timeout", value)


def apply(config: Any, mcp_configs: Sequence[str] = (), inline: Sequence[str] = (), no_mcp: bool = False,
          allow: Sequence[str] = (), environ: Mapping[str, str] | None = None,
          warn: Any = None, trust_readonly: bool = False) -> list[str]:
    """Write the effective MCP servers into ``config``; returns the server names that will be started.

    Raises :class:`McpConfigError` for a bad flag. Unreadable files named by the environment only warn.
    """
    env = os.environ if environ is None else environ
    current = config.get("mcp.trust_readonly", False)
    from_config = current is True or str(current).strip().lower() in ("1", "true", "yes", "on")
    config.set("mcp.trust_readonly", bool(trust_readonly) or from_config)
    if no_mcp:
        config.set(_MCP_SERVERS_KEY, {})
        return []
    servers = _collect_servers(config, env, mcp_configs, inline, warn)
    _default_startup_timeout(servers, env)
    if servers:
        config.set(_MCP_SERVERS_KEY, servers)
    rules = [allow_rule(a) for a in allow]
    if rules:
        current = config.get("permissions.allow", [])
        config.set("permissions.allow", list(current) + rules if isinstance(current, list) else rules)
    return [n for n, r in servers.items() if not (isinstance(r, dict) and r.get("enabled") is False)]
