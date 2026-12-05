# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: Nemotron 3 Ultra, claude-opus-5-5
# Licensed under MIT License

"""Orchestrator package — multi-agent orchestration layer for ai-rex.

This package contains all orchestration logic that was previously embedded in the runtime:
- TaskSpawnTool (real implementation, not stub)
- Role policies (model class, max_steps, allowed tools, sandbox profile)
- Orchestrator class (spawn_subagent, run_agent, worktree management)
- Review gates, git workflow, push decisions

Moved from the top-level ``orchestrator`` package to ``ai_runtime_rex.extras.orchestrator`` in cleanup step 12;
``orchestrator`` stays as a deprecated alias for one release.
"""

from .policy import RolePolicy, get_role_policy, load_policy_file
from .orchestrator import Orchestrator, SubagentHandle, AgentContext
from .taskspawn import TaskSpawnTool, create_taskspawn_tool

__all__ = [
    "TaskSpawnTool",
    "create_taskspawn_tool",
    "RolePolicy",
    "get_role_policy",
    "load_policy_file",
    "Orchestrator",
    "SubagentHandle",
    "AgentContext",
]

from ai_runtime_rex import __version__  # noqa: E402  (single version source)
