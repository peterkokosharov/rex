# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The value types of ``rexlib.container``: ``Container``, ``OsInfo``, ``Evidence`` and the allowed values.

Every field is a HINT about where the runtime lives, for choosing a renderer or a default. Never use any of it
for a security decision: every source (code, file, environment, process names) can be set by whoever starts the
process.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NamedTuple

HOST_APPS: tuple[str, ...] = ("intellij", "vscode", "windows-terminal", "conhost", "apple-terminal", "iterm", "ssh",
                              "tmux", "screen", "unknown")
MODES: tuple[str, ...] = ("native", "docker", "sandbox", "embedded")  # "embedded" is only ever declared
CHANNELS: tuple[str, ...] = ("tui", "gui", "web", "cli", "embedded")  # "embedded" is only ever declared
HINTS: tuple[str, ...] = ("ci", "codespaces", "flatpak", "podman", "wsl")
DECLARABLE: tuple[str, ...] = ("channel", "host_app", "interactive", "mode")  # keys of code, config and env
UNKNOWN = "unknown"

SOURCE_CODE = "declared in code"
SOURCE_CONFIG = "config file"
SOURCE_ENV = "env REX_CONTAINER"
DETECTED = "detected: "  # prefix of every detected source


class ContainerError(ValueError):
    """A declared value or a config / ``REX_CONTAINER`` entry that is not allowed (the message names it)."""


class Evidence(NamedTuple):
    """Why a field has its value: ``(field, value, source)``; ``source`` is ``"declared in code"``,
    ``"config file"``, ``"env REX_CONTAINER"`` or ``"detected: <what>"``. Field ``"refused"`` records a config or
    environment value that was ignored (its value is the reason)."""
    field: str
    value: str
    source: str


@dataclass(frozen=True)
class OsInfo:
    """The operating system: ``system`` (Windows, Linux, Darwin ...), ``release``, ``distro`` (from
    ``/etc/os-release`` where present, else ``"unknown"``) and ``machine`` (AMD64, x86_64, arm64 ...)."""
    system: str = UNKNOWN
    release: str = UNKNOWN
    distro: str = UNKNOWN
    machine: str = UNKNOWN


@dataclass(frozen=True)
class Container:
    """Where this runtime lives (like a browser's User-Agent): HINTS for picking a renderer, never for security.

    ``host_app`` is the program around the process (one of ``HOST_APPS``), ``mode`` how it is packaged (``native``,
    ``docker`` = any OCI container incl. Podman, ``sandbox``, ``embedded``), ``hints`` extra facts (``HINTS``:
    wsl, ci, codespaces, flatpak, podman), ``channel`` how the app talks to its user (``CHANNELS``), ``interactive``
    whether stdin and stdout are a terminal, ``evidence`` the source of every value."""
    os: OsInfo
    host_app: str
    mode: str
    hints: tuple[str, ...]
    channel: str
    interactive: bool
    evidence: tuple[Evidence, ...]

    def __post_init__(self) -> None:
        check_value("host_app", self.host_app)
        check_value("mode", self.mode)
        check_value("channel", self.channel)
        if not isinstance(self.interactive, bool):
            raise ContainerError(f"interactive must be a bool, not {type(self.interactive).__name__}")
        unknown = [h for h in self.hints if h not in HINTS]
        if unknown:
            raise ContainerError(f"unknown hint {unknown[0]!r}; allowed: {', '.join(HINTS)}")

    def source_of(self, field: str) -> str:
        """The source of ``field`` (``"os.system"``, ``"host_app"``, ...), ``""`` when none was recorded."""
        return next((e.source for e in self.evidence if e.field == field), "")

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready dict (``evidence`` as a list of ``{field, value, source}``)."""
        return {"os": {"system": self.os.system, "release": self.os.release, "distro": self.os.distro,
                       "machine": self.os.machine},
                "host_app": self.host_app, "mode": self.mode, "hints": list(self.hints), "channel": self.channel,
                "interactive": self.interactive, "evidence": [e._asdict() for e in self.evidence]}


def check_value(field: str, value: object, position: str = "") -> None:
    """Raise ``ContainerError`` unless ``value`` is allowed for the declarable ``field``. Messages name a known key,
    never a value and never an unknown key (either may be a secret pasted into the wrong place; messages end up in
    ``evidence``): an unknown key is reported by ``position`` (``"REX_CONTAINER entry 2"``)."""
    allowed = {"host_app": HOST_APPS, "mode": MODES, "channel": CHANNELS}.get(field)
    if field == "interactive":
        if not isinstance(value, bool):
            raise ContainerError("interactive must be true or false")
        return
    if allowed is None:
        where = f" at {position}" if position else ""
        raise ContainerError(f"unknown key{where} (not shown); allowed: {', '.join(DECLARABLE)}")
    if value not in allowed:
        raise ContainerError(f"{field}: value not allowed; allowed: {', '.join(allowed)}")


def shown(value: object) -> str:
    """``repr(value)`` cut to 40 characters, for error messages."""
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."
