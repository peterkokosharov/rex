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

# kikolib comes from PyPI (kikolib>=0.3.1,<0.4): a pip dependency of the wheel; the Windows zip, the installer
# and the deb carry the files of the pinned wheel next to the engine (scripts/kikolib_wheel.py).
import sys as _sys
from pathlib import Path as _Path

_ROOT = _Path(__file__).resolve().parent.parent.parent
# rexlib (the library the engine moves into, step S2 on). Only a checkout has the project folder <root>/rexlib
# with the package rexlib/rexlib: append that folder then. The wheel, deb, zip and installer carry the package top
# level (<root>/rexlib/__init__.py, importable already); appending that folder would make its sub-modules
# importable as top-level modules (a second class identity).
if (_ROOT / "rexlib" / "rexlib" / "__init__.py").is_file() and str(_ROOT / "rexlib") not in _sys.path:
    _sys.path.append(str(_ROOT / "rexlib"))


KIKOLIB_NEED = "kikolib>=0.3.1,<0.4"
# A checkout run without a pip-installed kikolib imports the pinned wheel that scripts/kikolib_wheel.py cached
# (checksum-checked when downloaded); a wheel of pure Python modules is importable straight from sys.path.
_KIKOLIB_CACHE = _ROOT / "build" / "kikolib-wheel"


def _check_kikolib() -> None:
    # kikolib 0.3.x from 0.3.1 on, like rexlib-py. YAML is read by the engine's own yaml_lite (kikolib 0.3.0
    # removed it). Same rule in guard/entrypoint.py.
    try:
        import kikolib as _k
    except ImportError:
        wheels = sorted(_KIKOLIB_CACHE.glob("kikolib-0.3.*-py3-none-any.whl"))
        if not wheels:
            raise ImportError(f"rex needs {KIKOLIB_NEED}; install it: pip install \"{KIKOLIB_NEED}\" (or, in a "
                              "checkout: python scripts/kikolib_wheel.py path)") from None
        _sys.path.append(str(wheels[-1]))
        import kikolib as _k
    _v = str(getattr(_k, "__version__", "unknown"))
    _parts = _v.split(".")
    if _parts[:2] != ["0", "3"] or not (len(_parts) > 2 and _parts[2].isdigit() and int(_parts[2]) >= 1):
        raise ImportError(f"rex needs {KIKOLIB_NEED}; found {_v} at {getattr(_k, '__file__', '?')}")


def _check_rexlib() -> None:
    """An installed rexlib wins over the checkout copy (appended): refuse a wrong version or a namespace package."""
    cached = _sys.modules.get("rexlib")
    if cached is not None and getattr(cached, "__file__", None) is None:
        # `import rexlib` from the checkout root before this module ran: the project folder seen as a namespace.
        for name in [n for n in _sys.modules if n == "rexlib" or n.startswith("rexlib.")]:
            del _sys.modules[name]
    import rexlib as _r
    _v = str(getattr(_r, "__version__", "unknown"))
    _where = getattr(_r, "__file__", None) or list(getattr(_r, "__path__", []))
    if getattr(_r, "__file__", None) is None or _v.split(".")[:2] != ["0", "9"]:
        raise ImportError(f"rex needs rexlib 0.9.x as a regular package; found {_v} at {_where}")


_check_kikolib()
_check_rexlib()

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
