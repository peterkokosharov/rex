# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Role profiles: a small TOML file on top of the engine's instruction layers (docs/AGENT-PROFILES.md).

    description = "Hans: answers users' questions from the user guide; never changes anything"
    layers = "roles/hans"     # agents/roles/hans/LAYER.md beside the TOML file (the engine's agent.profile)
    tools = ["fileops"]       # tool names; [] = plain chat
    local_tools = true        # tools run on this machine (no Docker guard)

A role is read-only unless its file says otherwise, and the engine enforces it, not the prompt:

    access = "read"           # default: read, list, glob, grep only. "write" adds fileops write/edit, "exec" adds commands
    allow = ["bash(mvn test)"]   # only with write/exec: exact tool rules; everything not listed is denied

The profile replaces the engine's ``permissions`` and ``hooks`` sections and pins ``cli.unsafe_local_tools``, so
no environment variable (``AI_REX_PERMISSIONS*``, ``AI_REX_HOOKS*``, ``AI_REX_CLI__*``), stored "allow always" or
allow buffer can widen a role. The deny list (writes, commands, network, MCP, as far as ``access`` does not grant
them) beats every allow. A ``Runtime`` has no asker, so anything that would ask is denied too. Reads are not
confined: a role can read everything under the working folder (``.env`` files included). Unknown keys are refused.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ai_runtime_rex.core.permissions.actions import PROFILE_BASH_ALLOW

from .config import ConfigError

BUILTIN_DIR = Path(__file__).with_name("profiles")
KEYS = {"description", "layers", "tools", "local_tools", "access", "allow"}
ACCESS = ("read", "write", "exec")
# Tools an allow rule may name, per access level (the profile file is the only place allow rules come from).
ALLOW_TOOLS = {"read": (), "write": ("fileops", "edit"), "exec": ("fileops", "edit", "bash", "git")}

# Deny rules per access level. Deny beats allow, so what a level does not grant stays shut whatever else is added.
# fileops has two mutating operations (write, edit); read/list/glob/grep never change anything.
_NO_NETWORK = ["webfetch", "websearch", "mcp__*"]
DENY = {
    "read": ["fileops(write:**)", "fileops(edit:**)", "fileops(write:*)", "fileops(edit:*)", "edit", "bash", "git",
             *_NO_NETWORK],
    "write": ["bash", "git", *_NO_NETWORK],
    "exec": list(_NO_NETWORK),
}


@dataclass(frozen=True)
class Profile:
    name: str
    description: str = ""
    layers: str = ""
    tools: list[str] = field(default_factory=list)
    local_tools: bool = False
    access: str = "read"
    allow: list[str] = field(default_factory=list)
    layer_root: "Path | None" = None
    source: str = ""

    def overrides(self) -> dict[str, Any]:
        """Engine settings (``Config.set`` keys) that make this profile active."""
        out: dict[str, Any] = {
            "permissions": {"persist": False, "store_file": None, "allow_buffer_size": None, "ask": [],
                            "allow": list(self.allow), "profile_bash_allow": PROFILE_BASH_ALLOW,
                            "deny": list(DENY[self.access]),
                            "defaults": {"read": "allow", "guard": "deny", "sandbox": "deny"}},
            "hooks": {},  # a hook can answer an ask; a role has none
            "cli.unsafe_local_tools": bool(self.local_tools),  # pinned either way: the environment cannot flip it
        }
        if self.layers:
            out["agent.profile"] = self.layers
        if self.layer_root is not None:
            out["agent.layer_paths"] = [str(self.layer_root)]
        return out


def _file_of(name_or_path: "str | os.PathLike[str]") -> Path:
    text = os.fspath(name_or_path)
    if text.endswith(".toml") or "/" in text or "\\" in text:
        return Path(text).expanduser()
    if not text.replace("-", "").replace("_", "").isalnum():
        raise ConfigError(f"profile name {text!r}: letters, digits, '-' and '_' only")
    return BUILTIN_DIR / f"{text}.toml"


def _check(data: dict[str, Any], where: str) -> None:
    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise ConfigError(f"profile {where}: unknown key(s) {unknown}; known: {sorted(KEYS)}")
    tools = data.get("tools", [])
    if not isinstance(tools, list) or not all(isinstance(t, str) and t for t in tools):
        raise ConfigError(f"profile {where}: tools must be a list of tool names")
    access = data.get("access", "read")
    if access not in ACCESS:
        raise ConfigError(f"profile {where}: access must be one of {list(ACCESS)}")
    allow = data.get("allow", [])
    if not isinstance(allow, list) or not all(isinstance(r, str) and r.strip() for r in allow):
        raise ConfigError(f"profile {where}: allow must be a list of rule strings")
    from ai_runtime_rex.core.permissions.rules import RuleParseError, parse_rule

    for text in allow:
        try:
            rule = parse_rule(text, "allow")
        except RuleParseError as exc:
            raise ConfigError(f"profile {where}: allow rule {text!r}: {exc}") from None
        if rule.tool not in ALLOW_TOOLS[access]:
            raise ConfigError(f"profile {where}: allow rule {text!r}: access {access!r} allows rules for "
                              f"{list(ALLOW_TOOLS[access])} only")
    for key, kind in (("description", str), ("layers", str), ("local_tools", bool)):
        if key in data and not isinstance(data[key], kind):
            raise ConfigError(f"profile {where}: {key} must be a {kind.__name__}")


def load_profile(name_or_path: "str | os.PathLike[str]") -> Profile:
    """A built-in profile by name (``"hans"``) or a profile file by path; ConfigError when missing or bad."""
    path = _file_of(name_or_path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"profile not found: {name_or_path}") from None
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"profile {path}: {exc}") from None
    _check(data, str(path))
    root = path.parent / "agents"
    return Profile(name=path.stem, description=data.get("description", ""), layers=data.get("layers", ""),
                   tools=list(data.get("tools", [])), local_tools=bool(data.get("local_tools", False)),
                   access=data.get("access", "read"), allow=list(data.get("allow", [])),
                   layer_root=root if root.is_dir() else None, source=str(path))
