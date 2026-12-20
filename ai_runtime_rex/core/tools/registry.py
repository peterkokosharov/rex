# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License
"""``ToolRegistry`` moved to ``rexlib.tools.registry`` (rexlib step S3); the app-wide registry stays here."""

from rexlib.tools.registry import ToolRegistry

_registry: ToolRegistry | None = None


def get_registry() -> ToolRegistry:
    """The app's one ToolRegistry (rexlib itself has no global registry)."""
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry
