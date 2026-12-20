# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Wires the rex_tools host seam to this program (settings, state folder, own roots, audit log, kikolib HTTP).

Imported first by ``core/__init__``. A hook given as ``"module:name"`` is looked up on every call, so a test patch
on ``core.config.get_config``, ``paths.state_home`` or ``config.DEFAULT_ENV_PATH`` still takes effect.
"""
from pathlib import Path

from rex_tools import host


def _own_roots_base() -> list[Path]:
    from .config import config as cfg, paths
    return [paths.config_dir(), cfg.DEFAULT_ENV_PATH, paths.state_home(),
            *(Path.home() / ".config" / name for name in paths.LEGACY_CONFIG_DIR_NAMES)]


host.configure(get_config="ai_runtime_rex.core.config:get_config", own_roots_base=_own_roots_base,
               state_home="ai_runtime_rex.core.config.paths:state_home", audit_logger="ai_runtime_rex.core.logging:AuditLogger",
               http_factory="kikolib.http:client", ca_context="kikolib.http:ca_context")
