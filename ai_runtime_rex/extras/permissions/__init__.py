# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""The old role-based permission system (legacy, used by the ``REX`` facade; C14).

The engine's permission model (rules, allow buffer, base types) stays in ``rex_tools.permissions``.
"""

from __future__ import annotations

from .executor import PermissionCheckingExecutor, create_permission_executor
from .policy import DefaultPermissionPolicy

__all__ = ["DefaultPermissionPolicy", "PermissionCheckingExecutor", "create_permission_executor"]
