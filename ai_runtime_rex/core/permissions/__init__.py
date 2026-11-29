# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License

"""Permission policy engine for REX Runtime."""

from __future__ import annotations

from typing import Any

from .base import (
    PermissionResult,
    PermissionRule,
    PermissionPolicy,
    PermissionDeniedError,
    PermissionAskError,
)
from .rules import PermissionRules, Rule, RuleParseError, RuleVerdict, parse_rule

__all__ = [
    "PermissionResult",
    "PermissionRule",
    "PermissionPolicy",
    "PermissionDeniedError",
    "PermissionAskError",
    "DefaultPermissionPolicy",
    "PermissionCheckingExecutor",
    "create_permission_executor",
    "PermissionRules",
    "Rule",
    "RuleParseError",
    "RuleVerdict",
    "parse_rule",
]

def __getattr__(name: str) -> Any:
    """Deprecated re-exports moved to ``ai_runtime_rex.extras.permissions`` in cleanup step 12."""
    from ai_runtime_rex import _shim

    return _shim.moved_name(__name__, name)
