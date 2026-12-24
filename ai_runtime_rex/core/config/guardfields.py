# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-6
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
    ("mode", Field(type=str, default="copy",
                   description="copy (the only mode): the container works on a copy of the workspace and rex syncs "
                               "validated changes back; mount was removed and is refused")),
    ("copy_max_files", Field(type=int, default=50000, description="Copy mode: most files copied in (start refuses above)")),
    ("copy_max_bytes", Field(type=int, default=1073741824, description="Copy mode: most bytes copied in")),
    ("copy_timeout", Field(type=int, default=120, description="Copy mode: seconds allowed for the copy in")),
    ("copy_keep_sessions", Field(type=int, default=10,
                                 description="Copy mode: saved held/conflict copies of this many past sessions are kept")),
    ("copy_keep_days", Field(type=int, default=7,
                             description="Copy mode: saved held/conflict copies older than this many days are removed")),
    ("sync", Field(type=str, default="turn", choices=["turn", "manual"],
                   description="Copy mode: sync at the end of every agent turn, or only on /sync")),
    ("sync_max_file_bytes", Field(type=int, default=4194304,
                                  description="Copy mode: a changed file above this is held for approval")),
    ("sync_max_bytes", Field(type=int, default=524288000, description="Copy mode: a sync above this waits for approval")),
    ("read_only", Field(type=list, default=[],
                        description="Copy mode: paths (files or folders) whose changes never reach the host")),
    ("read_only_except", Field(type=list, default=[],
                               description="Copy mode: exact files inside a read_only folder that may change")),
    ("sync_max_deletes", Field(type=int, default=50, description="Copy mode: more deletions in one sync wait for approval")),
)


def docker_guard_schema() -> ConfigSchema:
    """The ``docker_guard`` section of the runtime schema."""
    return _section(DOCKER_GUARD_FIELDS)
