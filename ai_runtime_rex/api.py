# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Embedding API: ``from ai_runtime_rex.api import Agent``.

A thin facade over ``runtime.embed.Session`` for in-process use (an ERP application, scripts). It never installs a
Ctrl+C handler, registers no atexit hook, writes nothing to stdout/stderr and keeps no history file::

    agent = Agent(model="sonnet", port=4000)
    print(agent.run("Summarise: ..."))
    for chunk in agent.stream("Explain it again"):
        ...

Tools: ``tools=None`` or ``[]`` means NO tools (plain chat); a list of names (``["fileops", "bash"]``, globs
allowed) enables only those; ``tools="all"`` enables the full coding tool set. The workspace is the current
directory. Permission questions are denied unless an ``asker`` is given.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Optional

from ai_runtime_rex.runtime.embed import AgentEvent, Session
from ai_runtime_rex.runtime.envconfig import env_config
from ai_runtime_rex.runtime.providers import make_llm

__all__ = ["Agent", "AgentEvent"]


class _NullSessionManager:
    """Keeps no history on disk (the default session manager appends to ~/.config/ai-rex)."""

    session_id = "embedded"
    checkpoint_manager = None

    def append(self, entry_type: str, data: dict[str, Any]) -> None:  # NOSONAR S1172 - no-op session store: same signature as the real one
        return None


class Agent:
    def __init__(
        self,
        model: Optional[str] = None,
        port: Optional[int] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        provider: Optional[str] = None,
        tools: "list[str] | str | None" = None,
        asker: Any = None,
        llm_client: Any = None,
        config_overrides: Optional[dict[str, Any]] = None,
    ) -> None:
        """Defaults: model ``sonnet``, gateway ``http://127.0.0.1:4000`` (see ``envconfig`` for the variables
        that apply when an argument is left out). ``llm_client`` replaces the HTTP client (tests, in-process kiko)."""
        cfg = env_config(model=model, port=port, base_url=base_url, api_key=api_key, provider=provider)
        if llm_client is None:
            llm_client = make_llm(cfg)  # None = OpenAI-compatible: the engine's own client
        tool_names = None if tools == "all" else list(tools or [])
        self._session = Session(
            config=cfg, llm_client=llm_client, tools=tool_names, asker=asker, config_overrides=config_overrides,
            session_manager=_NullSessionManager(), install_signal_handler=False, quiet=True,
        )

    @property
    def model(self) -> str:
        return str(self._session._cfg.get("liteLLM.model"))

    def run(self, text: str) -> str:
        """Send one user message, block, return the final answer text. Raises on LLM errors."""
        return self._session.send(text) or ""

    def stream(self, text: str, events: bool = False) -> Iterator[Any]:
        """Yield the answer text chunks as they arrive (``events=True``: ``AgentEvent`` objects incl. tool
        start/end, permission questions and answers, a 'final'/'error' event and then a 'context' event; see
        ``docs/AI-REX-AGENT-API.md``). Without ``events`` an LLM error raises ``RuntimeError``."""
        inner = self._session.stream(text)
        try:
            for ev in inner:
                if events:
                    yield ev
                elif ev.kind == "token":
                    yield ev.text
                elif ev.kind == "error":
                    raise RuntimeError(ev.text)
        finally:
            inner.close()  # an early break/close of our generator stops the rex-session worker thread

    def reset(self) -> None:
        """Forget the conversation so far."""
        self._session.reset()

    def set_model(self, name: str) -> dict[str, Any]:
        """Use model ``name`` from the next request on; returns the new context status (``context_usage()``
        shape) computed against the new model's window. An empty name raises ValueError; when the status cannot be
        computed the model is still switched and RuntimeError says why. The switch takes effect between turns:
        called during a turn it applies when that turn ends. It may block once per new model (context-window
        probe, cached), so a UI calls it off its UI thread."""
        result = self._session.set_model(name)
        if result["error"]:
            raise RuntimeError(result["error"])
        return result["context"] or {"model": name}

    def list_models(self) -> list[str]:
        """Model ids the backend offers (for a model picker); [] when the client cannot list. Blocks on the
        network (call it off a UI thread); an HTTP failure raises RuntimeError."""
        return self._session.list_models()

    def status(self) -> dict[str, Any]:
        """``{"model", "base_url", "tools_mode", "shell", "allow_buffer", "max_steps"}`` for a status line or a
        doctor; never contains a key (see ``Session.status``)."""
        return self._session.status()

    def context_usage(self) -> dict[str, Any]:
        """Context status: ``{"used", "limit", "percent", "model", "source"}`` (the same values as the 'context'
        event, without its one-time ``warning`` flag)."""
        return self._session.context_usage()

    def interrupt(self) -> None:
        self._session.interrupt()

    def close(self) -> None:
        """Publish the ``stop`` host event and release MCP connections (only started with ``tools="all"``)."""
        loop = self._session.loop
        getattr(loop, "stop", loop.close_mcp)()

    def __enter__(self) -> "Agent":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
