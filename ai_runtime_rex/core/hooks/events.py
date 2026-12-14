# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Publishing the host events (docs/HOOKS.md): one dict payload to the in-process subscribers
(``HookEngine.subscribe``) and to the configured hook commands (``hooks.<event>`` in the config).

``publish(loop, event, **fields)`` never raises: a subscriber or hook that fails is logged and the loop goes on.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ai_runtime_rex.textmask import mask_bounded, mask_deep

from . import HookEvent
from .commands import HOST

log = logging.getLogger(__name__)


MAX_FIELD_CHARS = 4000


def safe_text(text: str) -> str:
    """Text for a payload: secret-looking values masked (the full text first), then cut."""
    text = mask_bounded(text)
    return text if len(text) <= MAX_FIELD_CHARS else text[:MAX_FIELD_CHARS] + "..."


def safe_args(args: dict[str, Any]) -> dict[str, Any]:
    """Tool arguments for a payload: masked and every long string cut (the tool itself still gets the real ones)."""
    def cut(v: Any) -> Any:
        if isinstance(v, str):
            return v if len(v) <= MAX_FIELD_CHARS else v[:MAX_FIELD_CHARS] + "..."
        if isinstance(v, dict):
            return {k: cut(x) for k, x in v.items()}
        if isinstance(v, list):
            return [cut(x) for x in v]
        return v
    return cut(mask_deep(args, bound=True))


def build_payload(loop: Any, event: HookEvent, **fields: Any) -> dict[str, Any]:
    """The common part (event, host, session_id, agent_id, role, cwd, model) plus the event's own ``fields``.
    ``agent_id`` and ``role`` are None for the top-level session."""
    sub_agent = getattr(loop, "depth", 0) > 0 or getattr(loop, "agent_id", "default") != "default"
    try:
        model = str(loop._model_name())
    except Exception:
        model = ""
    payload: dict[str, Any] = {
        "event": event.value,
        "host": HOST,
        "session_id": getattr(getattr(loop, "session_manager", None), "session_id", None),
        "agent_id": getattr(loop, "agent_id", None) if sub_agent else None,
        "role": getattr(loop, "role", None) if sub_agent else None,
        "cwd": str(Path.cwd()),
        "model": model,
    }
    payload.update(fields)
    return payload


def publish(loop: Any, event: HookEvent, **fields: Any) -> dict[str, Any]:
    """Build the payload of ``event`` and hand it to the subscribers and the hook commands; returns the payload."""
    payload = build_payload(loop, event, **fields)
    try:
        results = loop.hook_engine.trigger(
            event, session_id=payload["session_id"] or "", agent_id=payload["agent_id"] or "",
            role=payload["role"] or "", payload=payload,
        )
        if event is HookEvent.SESSION_START:  # a string answer is extra start context
            loop.extra_start_context.extend(r for r in results if isinstance(r, str) and r.strip())
    except Exception as exc:
        log.warning("subscribers of %s failed: %s", event.value, exc)
    runner = getattr(getattr(loop, "gate", None), "hooks", None)
    if runner is not None and hasattr(runner, "run_event"):
        try:
            runner.run_event(event.value, payload)
        except Exception as exc:
            log.warning("hook commands of %s failed: %s", event.value, exc)
    return payload


def announce_start(loop: Any, top_level: bool) -> None:
    """The loop is built: tell the tool hooks who calls and publish ``session_start`` (top-level loops only).
    The host calls ``loop.stop()`` when the session ends (a library registers no exit hook)."""
    loop._stopped = False
    runner = getattr(getattr(loop, "gate", None), "hooks", None)
    if runner is not None and not getattr(runner, "caller", None):
        who = build_payload(loop, HookEvent.PRE_TOOL)
        runner.caller = {k: who[k] for k in ("agent_id", "role", "session_id")}
    loop.extra_start_context = []
    if top_level:
        publish(loop, HookEvent.SESSION_START, source="startup")
        if loop.extra_start_context:  # a subscriber added start context: it belongs in the prompt too
            loop.system_prompt = loop._build_system_prompt(include_tools=True)
            loop.system_prompt_no_tools = loop._build_system_prompt(include_tools=False)


def announce_stop(loop: Any) -> None:
    """Publish ``stop`` once (top-level loops only; a sub-agent ends with its parent's turn)."""
    if getattr(loop, "_stopped", False) or getattr(loop, "depth", 0) > 0:
        return
    loop._stopped = True
    publish(loop, HookEvent.STOP)



def safe_stop(loop: Any) -> None:
    """``loop.stop()`` for a host's shutdown path: never raises, not even on Ctrl+C (``loop`` may be None)."""
    stop = getattr(loop, "stop", None)
    if callable(stop):
        try:
            stop()
        except (Exception, KeyboardInterrupt) as exc:
            log.warning("stop failed: %s", exc)
