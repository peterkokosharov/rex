# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License

"""Tools framework.

The ``task`` tool (TaskSpawnTool) is orchestration, not engine: it lives in
``ai_runtime_rex.extras.orchestrator.taskspawn`` (cleanup step 13). ``TaskSpawnTool`` and
``create_taskspawn_tool`` from this package are deprecated aliases of that one implementation.
"""

from typing import Any

from .base import Tool, ToolSchema, ToolResult
from .registry import ToolRegistry
from .executor import ToolExecutor
from .fileops import FileOpsTool, create_fileops_tool
from .bash import BashTool, create_bash_tool
from .websearch import WebSearchTool, create_websearch_tool
from .git import GitTool, create_git_tool
from .diagram import DiagramTool, create_diagram_tool
from .skills import LoadSkillTool, ReadSkillFileTool, create_skill_tools

__all__ = [
    "Tool",
    "ToolSchema",
    "ToolResult",
    "ToolRegistry",
    "ToolExecutor",
    "FileOpsTool",
    "create_fileops_tool",
    "BashTool",
    "create_bash_tool",
    "WebSearchTool",
    "create_websearch_tool",
    "GitTool",
    "create_git_tool",
    "DiagramTool",
    "create_diagram_tool",
    "LoadSkillTool",
    "ReadSkillFileTool",
    "create_skill_tools",
]


def __getattr__(name: str) -> Any:
    """Deprecated re-exports: the ``task`` tool moved to ``ai_runtime_rex.extras.orchestrator`` (step 13)."""
    from ai_runtime_rex import _shim

    return _shim.moved_name(__name__, name)
