# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, nvidia-nemotron-super, claude-opus-5-5
# Licensed under MIT License

"""ai_runtime_rex.core - Core library for Runtime AI agent platform.

This is the real home of the engine (moved here from the top-level ``runtimelib`` package).
``runtimelib`` remains as a thin back-compat shim that re-exports this package.
"""

from __future__ import annotations

from typing import Any

# kikolib is a pinned, unmodified copy in <repo>/vendor/kikolib (see vendor/kikolib/README.md). Make it
# importable as the top-level package `kikolib`. Appended, so an installed system kikolib wins.
import sys as _sys
from pathlib import Path as _Path

_VENDOR = str(_Path(__file__).resolve().parent.parent.parent / "vendor")
if _VENDOR not in _sys.path:
    _sys.path.append(_VENDOR)
# rexlib (the library the engine moves into, step S2 on) is the project folder <repo>/rexlib with the package
# rexlib/rexlib; the zip and the installer keep that layout, the wheel and the deb carry it top-level.
_REXLIB = str(_Path(__file__).resolve().parent.parent.parent / "rexlib")
if _REXLIB not in _sys.path:
    _sys.path.append(_REXLIB)

def _check_kikolib() -> None:
    import kikolib as _k
    _v = str(getattr(_k, "__version__", "unknown"))
    if _v.split(".")[:2] != ["0", "2"]:
        raise ImportError(f"rex needs kikolib 0.2.x; found {_v} at {getattr(_k, '__file__', '?')}")


_check_kikolib()

from kikolib import factory as _factory, http as _kikolib_http  # noqa: E402,F401

# Pin the stdlib HTTP backend (never silently switch to WinHTTP on Windows).
_factory.choose("http", override="stdlib")

# Version: single source in ai_runtime_rex/__init__.py
from ai_runtime_rex import __version__  # noqa: E402

# CLI
from .cli import CommandRegistry, CommandHandler, ReadlineInterface, HistoryManager, ArgumentParser

# Config
from .config import Config, ConfigSchema, validate_config, DEFAULT_CONFIG_PATH, DEFAULT_ENV_PATH, get_config
from .config.sources import FileSource, EnvSource, CLISource, EnvVarSource, merge_sources

# LLM
from .llm import LiteLLMClient, ChatMessage, ToolCall, ChatCompletionChunk, ChatCompletion
from .llm.models import ModelRegistry, ModelInfo, ModelClass, get_registry

# Guard
from .guard import GuardClient, get_guard_client

# Tools
from .tools import Tool, ToolSchema, ToolResult, ToolRegistry, ToolExecutor
from .tools.fileops import FileOpsTool, create_fileops_tool
from .tools.bash import BashTool, create_bash_tool
from .tools.websearch import WebSearchTool, create_websearch_tool
from .tools.git import GitTool, create_git_tool

# Agent
from .agent import AgentLoop, AgentPolicy, AgentState, LoopOptions, create_agent_loop
from .agent.state import CheckpointManager
from .agent.callbacks import StreamingCallbacks, TokenCallback, ToolCallback, ThinkingCallback

# Session
from .session import SessionManager, SessionEntry, create_session_manager

# Hooks
from .hooks import HookEngine, HookRegistry, Hook, HookEvent, HookContext, get_hook_engine

# MCP
from .mcp import MCPClient, MCPClientManager, MCPServerConfig, MCPTool, MCPResource, MCPPrompt, get_mcp_manager

# Logging
from .logging import setup_logging, get_logger, AuditLogger, set_trace_id, set_session_id, clear_context

__all__ = [
    # Version
    "__version__",

    # CLI
    "CommandRegistry",
    "CommandHandler",
    "ReadlineInterface",
    "HistoryManager",
    "ArgumentParser",

    # Config
    "Config",
    "ConfigSchema",
    "validate_config",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_ENV_PATH",
    "FileSource",
    "EnvSource",
    "CLISource",
    "EnvVarSource",
    "merge_sources",

    # LLM
    "LiteLLMClient",
    "ChatMessage",
    "ToolCall",
    "ChatCompletionChunk",
    "ChatCompletion",
    "ModelRegistry",
    "ModelInfo",
    "ModelClass",
    "get_registry",

    # Guard
    "GuardClient",
    "get_guard_client",

    # Tools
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

    # Agent
    "AgentLoop",
    "AgentPolicy",
    "LoopOptions",
    "AgentState",
    "create_agent_loop",
    "CheckpointManager",
    "StreamingCallbacks",
    "TokenCallback",
    "ToolCallback",
    "ThinkingCallback",

    # Session
    "SessionManager",
    "SessionEntry",
    "create_session_manager",

    # Hooks
    "HookEngine",
    "HookRegistry",
    "Hook",
    "HookEvent",
    "HookContext",
    "get_hook_engine",


    # MCP
    "MCPClient",
    "MCPClientManager",
    "MCPServerConfig",
    "MCPTool",
    "MCPResource",
    "MCPPrompt",
    "get_mcp_manager",

    # Logging
    "setup_logging",
    "get_logger",
    "AuditLogger",
    "set_trace_id",
    "set_session_id",
    "clear_context",
]

def __getattr__(name: str) -> Any:
    """Deprecated re-exports: REX, AgentRole, ... (``ai_runtime_rex.extras.rex``, cleanup step 12) and the
    ``task`` tool (``ai_runtime_rex.extras.orchestrator.taskspawn``, step 13). They are not in ``__all__``, so
    ``import *`` loads no extras."""
    from ai_runtime_rex import _shim

    return _shim.moved_name(__name__, name)
