# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License

"""Agent core - ReAct loop with streaming and tool execution."""

from __future__ import annotations

from .loop import AgentLoop, create_agent_loop
from .compaction import compact_report
from .context_status import attach_stored, switch_model
from .policy import AgentPolicy, LoopOptions
from .state import AgentState, CheckpointManager
from .callbacks import StreamingCallbacks, TokenCallback, ToolCallback, ThinkingCallback
from .context import (
    compact_messages,
    compact_threshold,
    context_tokens,
    ensure_tool_results,
    estimate_tokens,
    resolve_context_window,
)

__all__ = [
    "AgentLoop",
    "AgentPolicy",
    "LoopOptions",
    "AgentState",
    "create_agent_loop",
    "compact_report",
    "attach_stored",
    "switch_model",
    "compact_messages",
    "ensure_tool_results",
    "compact_threshold",
    "context_tokens",
    "estimate_tokens",
    "resolve_context_window",
    "CheckpointManager",
    "StreamingCallbacks",
    "TokenCallback",
    "ToolCallback",
    "ThinkingCallback",
]