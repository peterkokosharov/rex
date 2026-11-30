# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""The ``docker_guard`` settings: one field per line, with the names and defaults ``GuardClient.from_config`` reads
(audit 2026-11-30: the schema said ``memory_limit`` / ``cpu_limit``, the code read ``memory`` / ``cpus``)."""

from __future__ import annotations

from .schema import ConfigSchema, Field

def _section(fields: tuple[tuple[str, Field], ...]) -> ConfigSchema:
    """A schema section holding ``fields`` in order."""
    section = ConfigSchema()
    for name, spec in fields:
        section.add_field(name, spec)
    return section


DOCKER_GUARD_FIELDS: tuple[tuple[str, Field], ...] = (
    ("image", Field(type=str, default="ai-rex-guard:latest", description="Guard container image")),
    ("memory", Field(type=str, default="4G", description="Container memory limit (docker --memory)")),
    ("cpus", Field(type=float, default=2.0, description="Container CPU limit (docker --cpus)")),
    ("pids_limit", Field(type=int, default=100, description="Container process limit")),
    ("allowed_domains", Field(type=str, default="", description="net.fetch domain policy inside the guard")),
    ("workspace_mount", Field(type=str, default="", description="Workspace folder to mount (default: cwd)")),
    ("network_mode", Field(type=str, default="none", choices=["none", "bridge", "host"],
                           description="Network mode")),
    ("engine", Field(type=str, default="docker",
                     description="Container engine: docker, podman or a full path to the executable")),
    ("network", Field(type=bool, default=False,
                      description="True: the guard container gets default networking (else network_mode)")),
    ("timeout", Field(type=int, default=30, description="Command timeout seconds")),
)


def docker_guard_schema() -> ConfigSchema:
    """The ``docker_guard`` section of the runtime schema."""
    return _section(DOCKER_GUARD_FIELDS)
