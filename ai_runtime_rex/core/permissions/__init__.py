# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License

"""The permission rules moved to ``rex_tools.permissions``; this path is an alias (see ``ai_runtime_rex._shim``)."""

# ruff: noqa: F401
from typing import Any

from rex_tools.permissions import PermissionResult, PermissionRule, PermissionPolicy, PermissionDeniedError
from rex_tools.permissions import PermissionAskError, PermissionRules, Rule, RuleParseError, RuleVerdict, parse_rule


def __getattr__(name: str) -> Any:
    """Deprecated re-exports moved to ``ai_runtime_rex.extras.permissions`` in cleanup step 12."""
    from ai_runtime_rex import _shim

    return _shim.moved_name(__name__, name)
