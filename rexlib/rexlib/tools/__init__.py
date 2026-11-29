# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The tool contract: ``Tool``, ``ToolSchema``, ``ToolResult``, ``ToolRegistry`` (instances only) and
``function_tool``. ``ToolExecutor`` (timeout and retry) is in ``rexlib.tools.executor``."""

from .base import Tool, ToolResult, ToolSchema
from .function_tool import FunctionTool, function_tool
from .registry import ToolRegistry

__all__ = ["FunctionTool", "Tool", "ToolRegistry", "ToolResult", "ToolSchema", "function_tool"]
