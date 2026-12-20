# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""MCP server lists from ``mcpServers`` JSON files (the format Claude Code and other clients use).

    {"mcpServers": {"name": {"command": "prog", "args": ["a"], "env": {"K": "v"}},
                    "web":  {"type": "http", "url": "https://host/mcp", "headers": {"Authorization": "..."}}}}

``${VAR}`` and ``${VAR:-default}`` inside strings are expanded from the environment (an unset ``${VAR}`` without a
default becomes "" with one warning on stderr). Nothing runs through a shell.

Server names: letters, digits, '-' and '_', but no '__' and no '_' at either end, so ``mcp__<server>__<tool>`` splits
one way only (an allow rule for server ``x`` must never cover a server ``x_``).
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .models import McpError, McpServerConfig

_VAR = re.compile(r"\$\{([A-Za-z_]\w*)(?::-([^}]*))?\}", re.ASCII)
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


class McpConfigError(McpError, ValueError):
    """A bad server list: unreadable file, bad JSON, bad name or entry (one line, for the user)."""


def _expand(value: Any, environ: Mapping[str, str], unset: set[str] | None = None) -> Any:
    """Expand ${VAR} / ${VAR:-default}; names of unset variables without a default go into ``unset``."""
    if isinstance(value, str):
        def one(m: re.Match[str]) -> str:
            name, default = m.group(1), m.group(2)
            if name in environ:
                return environ[name]
            if default is None and unset is not None:
                unset.add(name)
            return default if default is not None else ""
        return _VAR.sub(one, value)
    if isinstance(value, list):
        return [_expand(v, environ, unset) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, environ, unset) for k, v in value.items()}
    return value


def valid_server_name(name: str) -> bool:
    """Letters, digits, '-', '_'; no '__' and no '_' at either end (``mcp__<server>__<tool>`` must split once)."""
    return (isinstance(name, str) and bool(_NAME.match(name)) and "__" not in name
            and not name.startswith("_") and not name.endswith("_"))


def _read_servers(path: str | os.PathLike[str]) -> dict[str, Any]:
    """The ``mcpServers`` (or ``servers``) object of a JSON file; McpConfigError otherwise."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise McpConfigError(f"cannot read MCP config {path}: {exc.strerror or exc}") from exc
    except ValueError as exc:  # JSONDecodeError and bad encoding
        raise McpConfigError(f"MCP config {path} is not valid JSON: {exc}") from exc
    servers = data.get("mcpServers", data.get("servers")) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise McpConfigError(f'MCP config {path} has no "mcpServers" object')
    return servers


def _stdio_entry(where: str, raw: dict[str, Any], kind: str) -> dict[str, Any]:
    """``where`` = 'MCP config PATH: server NAME' for the messages."""
    if kind not in ("", "stdio"):
        raise McpConfigError(f"{where}: unknown type {kind!r}")
    command = raw.get("command")
    args = raw.get("args") or []
    if isinstance(command, str) and command:
        words = [command]
    elif isinstance(command, list) and command:
        words = [str(c) for c in command]
    else:
        raise McpConfigError(f"{where} has no command or url")
    if not isinstance(args, list):
        raise McpConfigError(f"{where}: args must be a list")
    entry: dict[str, Any] = {"command": words + [str(a) for a in args]}
    if isinstance(raw.get("env"), dict):
        entry["env"] = raw["env"]
    return entry


def _server_entry(where: str, raw: dict[str, Any]) -> dict[str, Any]:
    """One ``mcp.servers`` entry from an expanded file entry."""
    kind = str(raw.get("type") or raw.get("transport") or "").lower()
    if kind in ("sse", "websocket", "ws"):
        raise McpConfigError(f"{where}: transport {kind!r} is not supported (stdio and streamable http only)")
    if raw.get("url") or kind in ("http", "streamable-http", "streamable_http"):
        entry: dict[str, Any] = {"url": raw.get("url"), "type": "http"}
        if isinstance(raw.get("headers"), dict):
            entry["headers"] = raw["headers"]
    else:
        entry = _stdio_entry(where, raw, kind)
    if raw.get("disabled") is True or raw.get("enabled") is False:
        entry["enabled"] = False
    for src in ("timeout", "startup_timeout", "startupTimeout"):
        if raw.get(src) is not None:
            entry["startup_timeout" if src.startswith("startup") else "timeout"] = raw[src]
    return entry


def parse_file(path: str | os.PathLike[str], environ: Mapping[str, str] | None = None,
               warn: Any = None, warned: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Read a ``{"mcpServers": {...}}`` file into ``mcp.servers`` entries.

    An unset ``${VAR}`` without a default is reported once per name (``warn``, else stderr; ``warned`` holds the
    names already reported across files).
    """
    env = os.environ if environ is None else environ
    warn = warn or (lambda m: print(m, file=sys.stderr))
    warned = set() if warned is None else warned
    out: dict[str, dict[str, Any]] = {}
    for name, raw in _read_servers(path).items():
        if not isinstance(raw, dict):
            raise McpConfigError(f"MCP config {path}: server {name!r} is not an object")
        if not valid_server_name(str(name)):
            raise McpConfigError(f"MCP config {path}: bad server name {name!r} "
                                 "(letters, digits, '-' and single '_' inside only)")
        unset: set[str] = set()
        raw = _expand(raw, env, unset)
        for var in sorted(unset - warned):
            warned.add(var)
            warn(f"rex-mcp: MCP config {path}: server {name!r}: ${{{var}}} is not set; using an empty value")
        out[str(name)] = _server_entry(f"MCP config {path}: server {name!r}", raw)
    return out


def server_config(name: str, raw: Any) -> McpServerConfig | None:
    """One ``mcp.servers`` entry -> settings; None when disabled; ValueError when it names no command or url."""
    if not isinstance(raw, dict) or raw.get("enabled", True) is False:
        return None
    url = raw.get("url")
    kind = str(raw.get("type") or raw.get("transport") or "").lower()
    if url or kind in ("http", "streamable-http", "streamable_http"):
        if not isinstance(url, str) or not url:
            raise ValueError("no url configured")
        headers = raw.get("headers") if isinstance(raw.get("headers"), dict) else {}
        cfg = McpServerConfig(name=name, command=[], transport="http", url=url,
                              headers={str(k): str(v) for k, v in headers.items()})
    else:
        command = raw.get("command")
        if isinstance(command, str):
            command = [command]
        if not isinstance(command, list) or not command:
            raise ValueError("no command configured")
        env = raw.get("env") if isinstance(raw.get("env"), dict) else {}
        cfg = McpServerConfig(name=name, command=[str(c) for c in command],
                              env={str(k): str(v) for k, v in env.items()})
    if raw.get("timeout") is not None:
        cfg.timeout = _seconds(raw["timeout"], "timeout")
    if raw.get("startup_timeout") is not None:
        cfg.init_timeout = _seconds(raw["startup_timeout"], "startup_timeout")
    return cfg


def _seconds(value: Any, key: str) -> float:
    """A timeout from a config file: a finite number > 0 (bool, list, dict, NaN, inf, negative: ValueError)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{key} must be a number of seconds")
    try:
        seconds = float(value)
    except ValueError:
        raise ValueError(f"{key} must be a number of seconds") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{key} must be a finite number of seconds above 0")
    return seconds


def load_servers(paths: Sequence[str | os.PathLike[str]], environ: Mapping[str, str] | None = None,
                 warn: Any = None) -> dict[str, McpServerConfig]:
    """Read ``mcpServers`` files in order (a later file wins per server name); disabled servers are left out.

    Raises :class:`McpConfigError` for an unreadable file or a bad entry.
    """
    warned: set[str] = set()
    entries: dict[str, dict[str, Any]] = {}
    for path in paths:
        entries.update(parse_file(path, environ, warn, warned))
    configs = {}
    for name, entry in entries.items():
        try:
            config = server_config(name, entry)
        except ValueError as exc:
            raise McpConfigError(f"MCP server {name!r}: {exc}") from exc
        if config is not None:
            configs[name] = config
    return configs
