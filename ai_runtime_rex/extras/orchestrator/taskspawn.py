# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: Nemotron 3 Ultra, claude-opus-5-5
# Licensed under MIT License

"""The ``task`` tool: the one implementation (cleanup step 13; the engine keeps none).

Only the orchestrator registers it (``Orchestrator.create_taskspawn_tool``); the engine's default tool set never
contains it, and sub-agents never get it (DESIGN-orchestration D4: depth 1). Sub-agents are not run from this tool
yet, so it says so plainly instead of claiming a spawn. Old paths ``ai_runtime_rex.core.tools.taskspawn`` and
``ai_runtime_rex.core.tools.TaskSpawnTool`` are deprecated aliases of this module.
"""

from __future__ import annotations

from typing import Any, Optional, TYPE_CHECKING
from dataclasses import asdict, dataclass

if TYPE_CHECKING:
    from .orchestrator import Orchestrator

from .policy import get_role_policy

from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.tools.base import Tool, ToolResult, ToolSchema

NOT_IMPLEMENTED = "task spawning is not implemented in this build; no subagent was created"


@dataclass
class SpawnRequest:
    """Request to spawn a subagent."""
    prompt: str
    role: str = "CODER"
    tools: list[str] | None = None
    model_class: str | None = None
    max_steps: int | None = None
    worktree: bool = True


@dataclass
class SpawnResponse:
    """Response from spawning a subagent."""
    agent_id: str
    role: str
    worktree_path: str
    status: str  # "spawned", "running", "completed", "failed"
    result: str | None = None
    error: str | None = None


class TaskSpawnTool(Tool):
    """The ``task`` tool. Bound to an ``Orchestrator``, it takes role defaults from that orchestrator's policies;
    unbound, from the built-in role policies. Either way it runs no sub-agent yet (see ``execute``)."""

    def __init__(self, orchestrator: Optional["Orchestrator"] = None, config: Optional[Config] = None):
        schema = ToolSchema(
            name="task",
            description="Spawn a subagent to handle a delegated task",
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Task description for the subagent",
                    },
                    "role": {
                        "type": "string",
                        "description": "Role for the subagent (CODER, TESTER, REVIEWER, DEBUGGER, RESEARCHER, ORCHESTRATOR)",
                        "default": "CODER",
                    },
                    "tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Allowed tools for subagent (overrides role default)",
                    },
                    "model_class": {
                        "type": "string",
                        "description": "Model class override (OPUS, SONNET, HAIKU, FABLE, CODER, EYES, TUTOR, ROUTER)",
                    },
                    "max_steps": {
                        "type": "integer",
                        "description": "Maximum steps for subagent (overrides role default)",
                    },
                    "worktree": {
                        "type": "boolean",
                        "description": "Create isolated git worktree for subagent",
                        "default": True,
                    },
                },
                "required": ["prompt"],
            },
        )
        super().__init__("task", "Spawn a subagent to handle a delegated task", schema)
        self.orchestrator = orchestrator
        self.config = config

    def _role_policy(self, role: str) -> Any:
        """The role's policy: from the bound orchestrator (its policy file) or the built-in defaults."""
        getter = getattr(self.orchestrator, "get_policy", None)
        return getter(role) if callable(getter) else get_role_policy(role)

    def request(self, **kwargs: Any) -> SpawnRequest:
        """The spawn request of one call, with the role policy's defaults filled in."""
        role = str(kwargs.get("role") or "CODER").upper()
        policy = self._role_policy(role)
        return SpawnRequest(
            prompt=kwargs.get("prompt", ""),
            role=role,
            tools=list(kwargs.get("tools") or policy.allowed_tools),
            model_class=kwargs.get("model_class") or policy.model_class,
            max_steps=kwargs.get("max_steps") or policy.max_steps,
            worktree=bool(kwargs.get("worktree", True)),
        )

    def execute(self, **kwargs: Any) -> ToolResult:
        """Report honestly that no sub-agent runs: real delegation is the TaskManager of
        docs/DESIGN-orchestration.md section 4, not built yet. The request (with role defaults) is returned so a
        host can see what was asked; no agent id is invented and nothing claims success."""
        if not kwargs.get("prompt"):
            return ToolResult(tool_name="task", success=False, error="Missing required parameter: prompt")
        try:
            req = self.request(**kwargs)
        except Exception as e:  # a broken policy file must not crash the agent loop
            return ToolResult(tool_name="task", success=False, error=f"Task spawn failed: {e}")
        return ToolResult(tool_name="task", success=False, error=NOT_IMPLEMENTED,
                          result={"status": "not_implemented", "implemented": False, **asdict(req)})


def create_taskspawn_tool(orchestrator: Optional["Orchestrator"] = None,
                          config: Optional[Config] = None) -> "TaskSpawnTool":
    """Factory function to create TaskSpawnTool with optional orchestrator."""
    return TaskSpawnTool(orchestrator=orchestrator, config=config)