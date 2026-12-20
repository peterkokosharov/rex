# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-sonnet-5-5
# Licensed under MIT License

"""Hooks engine for extensibility."""

from __future__ import annotations

import logging
import threading
import warnings
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from ..tools.base import ToolResult
from ..agent.state import AgentState

log = logging.getLogger(__name__)


class HookEvent(Enum):
    """Hook event types."""
    # Tool events
    PRE_TOOL = "pre_tool"
    POST_TOOL = "post_tool"
    TOOL_ERROR = "tool_error"

    # Agent events
    AGENT_START = "agent_start"
    AGENT_STEP = "agent_step"
    AGENT_END = "agent_end"
    AGENT_ERROR = "agent_error"

    # Session events
    SESSION_START = "session_start"
    STOP = "stop"  # the session ends (docs/HOOKS.md)
    SESSION_END = "stop"  # old name, same event

    # Host events published to plug-ins (docs/HOOKS.md)
    PROMPT = "prompt"
    PRE_COMPACTION = "pre_compaction"
    POST_COMPACTION = "post_compaction"
    MODEL_CHANGED = "model_changed"

    # Subagent events
    SUBAGENT_SPAWN = "subagent_spawn"
    SUBAGENT_COMPLETE = "subagent_complete"

    # LLM events
    LLM_REQUEST = "llm_request"
    LLM_RESPONSE = "llm_response"
    LLM_STREAM = "llm_stream"


@dataclass
class HookContext:
    """Context passed to hooks."""
    event: HookEvent
    session_id: str
    agent_id: str = ""
    role: str = ""
    depth: int = 0
    agent_state: Optional[AgentState] = None
    tool_name: str = ""
    tool_args: dict[str, Any] = field(default_factory=dict)
    tool_result: Optional[ToolResult] = None
    llm_messages: list[dict] = field(default_factory=list)
    llm_response: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)  # the host events: see docs/HOOKS.md


class Hook(ABC):
    """Base hook class."""

    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @property
    @abstractmethod
    def events(self) -> list[HookEvent]:
        pass

    @abstractmethod
    def run(self, context: HookContext) -> Any:
        """Execute hook. Return value may modify behavior."""
        pass


class HookRegistry:
    """Registry for hooks."""

    def __init__(self) -> None:
        self._hooks: dict[HookEvent, list[Hook]] = {e: [] for e in HookEvent}
        self._lock = threading.Lock()  # events come from worker threads too

    def register(self, hook: Hook) -> None:
        """Register a hook."""
        with self._lock:
            for event in hook.events:
                self._hooks[event].append(hook)

    def unregister(self, hook: Hook) -> None:
        """Unregister a hook (safe from inside a running subscriber)."""
        with self._lock:
            for event in hook.events:
                if hook in self._hooks[event]:
                    self._hooks[event].remove(hook)

    def trigger(self, context: HookContext) -> list[Any]:
        """Trigger all hooks for an event."""
        results = []
        for hook in self.get_hooks_for(context.event):  # a copy: a subscriber may unsubscribe while we dispatch
            try:
                result = hook.run(context)
                results.append(result)
            except Exception as e:
                # Hook errors should not break the main flow
                log.warning("hook %s failed on %s: %s", hook.name, context.event.value, e)
        return results

    def get_hooks_for(self, event: HookEvent) -> list[Hook]:
        with self._lock:
            return list(self._hooks.get(event, []))


class HookEngine:
    """Main hooks engine."""

    def __init__(self, registry: Optional[HookRegistry] = None) -> None:
        self.registry = registry or HookRegistry()
        self._enabled = True

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    def trigger(self, event: HookEvent, **kwargs: Any) -> list[Any]:
        """Trigger hooks for event."""
        if not self._enabled:
            return []
        session_id = kwargs.pop("session_id", "")
        context = HookContext(event=event, session_id=session_id, **kwargs)
        return self.registry.trigger(context)

    def subscribe(self, events: list[HookEvent], callback: Callable[[HookContext], Any]) -> "Subscription":
        """Call ``callback(context)`` for each of ``events`` (``context.payload`` is the event's dict).

        A subscriber only observes: an exception is logged, never raised, and its return value is ignored, with one
        exception: a ``session_start`` subscriber may return a string, extra start context (see ``startctx``).
        Blocking a tool call stays with the ``hooks.pre_tool`` command hooks. Returns a handle with ``unsubscribe()``.
        """
        hook = _CallbackHook(callback, list(events))
        self.registry.register(hook)
        return Subscription(self, hook)

    def unsubscribe(self, event: HookEvent, callback: Callable[[HookContext], Any]) -> None:
        """Remove ``callback`` from ``event``."""
        for hook in list(self.registry.get_hooks_for(event)):
            if isinstance(hook, _CallbackHook) and hook.callback == callback:
                self._drop(event, hook)

    def _drop(self, event: HookEvent, hook: Hook) -> None:
        with self.registry._lock:
            if hook in self.registry._hooks[event]:
                self.registry._hooks[event].remove(hook)

    # Convenience methods
    def pre_tool(self, session_id: str, tool_name: str, tool_args: dict, agent_state: Optional[AgentState] = None) -> list[Any]:
        return self.trigger(HookEvent.PRE_TOOL, session_id=session_id, tool_name=tool_name, tool_args=tool_args, agent_state=agent_state)

    def post_tool(self, session_id: str, tool_name: str, tool_args: dict, tool_result: ToolResult, agent_state: Optional[AgentState] = None) -> list[Any]:
        return self.trigger(HookEvent.POST_TOOL, session_id=session_id, tool_name=tool_name, tool_args=tool_args, tool_result=tool_result, agent_state=agent_state)

    def tool_error(self, session_id: str, tool_name: str, tool_args: dict, error: Exception, agent_state: Optional[AgentState] = None) -> list[Any]:
        return self.trigger(HookEvent.TOOL_ERROR, session_id=session_id, tool_name=tool_name, tool_args=tool_args, metadata={"error": str(error)}, agent_state=agent_state)

    def agent_start(self, session_id: str, prompt: str, agent_state: AgentState) -> list[Any]:
        return self.trigger(HookEvent.AGENT_START, session_id=session_id, metadata={"prompt": prompt}, agent_state=agent_state)

    def agent_step(self, session_id: str, step: int, agent_state: AgentState) -> list[Any]:
        return self.trigger(HookEvent.AGENT_STEP, session_id=session_id, metadata={"step": step}, agent_state=agent_state)

    def agent_end(self, session_id: str, response: str, agent_state: AgentState) -> list[Any]:
        return self.trigger(HookEvent.AGENT_END, session_id=session_id, metadata={"response": response}, agent_state=agent_state)

    def session_start(self, session_id: str) -> list[Any]:
        return self.trigger(HookEvent.SESSION_START, session_id=session_id)

    def session_end(self, session_id: str) -> list[Any]:
        """Deprecated: the event is ``stop``; this publishes it with the minimal payload."""
        warnings.warn("HookEngine.session_end is deprecated; use loop.stop() (event 'stop')", DeprecationWarning,
                      stacklevel=2)
        return self.trigger(HookEvent.STOP, session_id=session_id,
                            payload={"event": "stop", "host": "rex", "session_id": session_id})


class _CallbackHook(Hook):
    """A plain function as a hook (``HookEngine.subscribe``)."""

    def __init__(self, callback: Callable[[HookContext], Any], events: list[HookEvent]) -> None:
        self.callback = callback
        self._events = events

    @property
    def name(self) -> str:
        return getattr(self.callback, "__name__", "subscriber")

    @property
    def events(self) -> list[HookEvent]:
        return self._events

    def run(self, context: HookContext) -> Any:
        return self.callback(context)


class Subscription:
    """Handle of ``HookEngine.subscribe``."""

    def __init__(self, engine: HookEngine, hook: _CallbackHook) -> None:
        self._engine, self._hook = engine, hook

    def unsubscribe(self) -> None:
        self._engine.registry.unregister(self._hook)


# Global hook engine
_engine: HookEngine | None = None


def get_hook_engine() -> HookEngine:
    global _engine
    if _engine is None:
        _engine = HookEngine()
    return _engine