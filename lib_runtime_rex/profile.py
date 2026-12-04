# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Role profiles: a small TOML file on top of the engine's instruction layers (docs/AGENT-PROFILES.md).

    description = "Hans: answers users' questions from the user guide; never changes anything"
    layers = "roles/hans"     # agents/roles/hans/LAYER.md beside the TOML file (the engine's agent.profile)
    tools = ["fileops"]       # tool names; [] = plain chat
    local_tools = true        # tools run on this machine (no Docker guard)

Read-only is the engine's rule, not the prompt's: the ``permissions`` section is replaced by ``READ_ONLY_PERMISSIONS``
(no persisted allow-always, no allow buffer, no allow rules, explicit deny of writes, edits and commands), and a
``Runtime`` has no asker, so every remaining question is denied. Unknown keys are refused (a typo must not widen a role).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ConfigError

BUILTIN_DIR = Path(__file__).with_name("profiles")
KEYS = {"description", "layers", "tools", "local_tools"}

# Every profile is read-only. The engine's own permission section is replaced (not merged) so that neither the
# shared allow-always store, an allow buffer, nor AI_REX_PERMISSIONS* / config-file allow rules can widen a role;
# deny beats allow, so the deny list also holds if some other layer adds an allow.
READ_ONLY_PERMISSIONS: dict[str, Any] = {
    "persist": False,
    "store_file": None,
    "allow_buffer_size": None,
    "allow": [],
    "ask": [],
    "defaults": {"read": "allow", "guard": "deny", "sandbox": "deny"},
    "deny": ["fileops(write|edit:**)", "fileops(write|edit:*)", "edit", "bash", "git", "webfetch", "websearch",
             "mcp__*"],
}


@dataclass(frozen=True)
class Profile:
    name: str
    description: str = ""
    layers: str = ""
    tools: list[str] = field(default_factory=list)
    local_tools: bool = False
    layer_root: "Path | None" = None
    source: str = ""

    def overrides(self) -> dict[str, Any]:
        """Engine settings (``Config.set`` keys) that make this profile active."""
        out: dict[str, Any] = {"permissions": {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
                                               for k, v in READ_ONLY_PERMISSIONS.items()}}
        if self.layers:
            out["agent.profile"] = self.layers
        if self.layer_root is not None:
            out["agent.layer_paths"] = [str(self.layer_root)]
        if self.local_tools:
            out["cli.unsafe_local_tools"] = True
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
                   layer_root=root if root.is_dir() else None, source=str(path))
