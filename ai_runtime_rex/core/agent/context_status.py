# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Context-window accounting of the agent loop (moved out of ``loop.py``, cleanup plan step 8).

``ContextStatusMixin`` is a base class of ``AgentLoop``; its methods use ``config``, ``llm``, ``state``,
``system_prompt``, ``tool_schemas``, ``on_context`` and ``_ctx_warned`` of the loop. ``switch_model`` is the one
model switch of the JSONL bridge and ``api.Agent.set_model`` (TUI plan E4).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from ..hooks import HookEvent
from ..hooks.events import publish
from ..llm.models import get_registry
from .context import (
    COMPACT_RATIO,
    DEFAULT_WARN_PERCENT,
    clamp_ratio,
    compact_cap,
    compact_threshold,
    context_tokens,
    overhead_tokens,
    resolve_context_window_info,
)

log = logging.getLogger(__name__)

GUESSED_NOTICE = "Context size of model {model} is unknown (default {window}); {how}."
DEFAULT_HOW = "set models.{model}.context_window in the configuration"


class ContextStatusMixin:
    """Context window, compaction threshold, token usage and the context warning for ``AgentLoop``."""

    config: Any
    llm: Any
    state: Any
    system_prompt: str
    tool_schemas: list
    on_context: Any
    _ctx_warned: bool
    context_how: str = DEFAULT_HOW  # where to set the window, worded by the host for its config (may use {model})

    def _model_name(self) -> str:
        return getattr(self.llm, "default_model", "") or self.config.get("liteLLM.model", "")

    def _endpoint_window(self, model: str) -> Optional[int]:
        probe = getattr(self.llm, "context_window", None)
        if not callable(probe):
            return None
        value = probe(model)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def context_window_info(self, model: Optional[str] = None) -> tuple[int, str]:
        """Context window of the current model (or ``model``) and its source (config/endpoint/table/name/default).
        The endpoint probe may block once per new model (up to a few seconds; the client caches it)."""
        return resolve_context_window_info(
            model or self._model_name(), self.config, get_registry(), self._endpoint_window
        )

    def context_window(self) -> int:
        """Context window in tokens for the currently selected model."""
        return self.context_window_info()[0]

    def compact_threshold(self) -> int:
        """Token count that triggers auto-compaction for the current model.

        Auto-compaction is mandatory: the ratio is clamped to 0.5-0.95.
        """
        ratio = clamp_ratio(self.config.get("cli.compact_ratio", COMPACT_RATIO))
        cap = compact_cap(self.config.get("cli.compact_max_tokens"))
        return compact_threshold(self.context_window(), ratio, cap)

    def overhead_tokens(self) -> int:
        """Estimated tokens of the system prompt and tool schemas sent on every request."""
        return overhead_tokens(self.system_prompt, self.tool_schemas)

    def context_usage(self) -> dict[str, int]:
        """Token accounting for /context and tests (``tokens`` = messages only)."""
        messages = context_tokens(self.state.messages)
        overhead = self.overhead_tokens()
        return {
            "tokens": messages,
            "overhead": overhead,
            "used": messages + overhead,
            "window": self.context_window(),
            "threshold": self.compact_threshold(),
            "messages": len(self.state.messages),
            "turn": self.state.turn,
        }

    def warn_percent(self) -> int:
        try:
            value = int(self.config.get("context.warn_percent", DEFAULT_WARN_PERCENT))
        except (TypeError, ValueError):
            return DEFAULT_WARN_PERCENT
        return min(100, max(1, value))

    def context_status(self, model: Optional[str] = None) -> dict[str, Any]:
        """The context status ``{"used","limit","percent","model","source"}`` of the current model (or of
        ``model``, e.g. one that is not active yet), plus ``guessed`` on a guessed window; no warning, no notice,
        no callback (safe for previews and polling)."""
        window, source = self.context_window_info(model)
        used = context_tokens(self.state.messages) + self.overhead_tokens()
        name = model or self._model_name()
        status: dict[str, Any] = {
            "used": used,
            "limit": window,
            "percent": used * 100 // max(1, window),
            "model": name,
            "source": source,
        }
        if source == "default":
            status["guessed"] = True  # the UI shows this permanently
        return status

    def _guess_notice(self, status: dict[str, Any]) -> Optional[str]:
        """User text the first time ``status['model']`` runs on a guessed window in this session, else None.
        Consumed only by ``report_context`` (previews and polling never use it up); logged at INFO."""
        model = status.get("model") or "?"
        seen: set[str] = self.__dict__.setdefault("_guessed_models", set())
        if model in seen:
            return None
        seen.add(model)
        how = (self.context_how or DEFAULT_HOW).format(model=model)
        text = GUESSED_NOTICE.format(model=model, window=_fmt_window(status["limit"]), how=how)
        log.info(text)
        return text

    def report_context(self) -> dict[str, Any]:
        """Recompute the context status, evaluate the warning and call ``on_context``.

        The status is ``context_status()`` plus ``"notice"`` (the first time per model on a guessed window) and
        ``"warning": True`` the first time the estimate reaches the warning
        percentage; falling below it (a larger model, a compaction) re-arms it.
        """
        status = self.context_status()
        if status.get("guessed"):
            notice = self._guess_notice(status)  # once per model; only here, never in previews
            if notice:
                status["notice"] = notice
        percent = status["percent"]
        if percent >= self.warn_percent():
            if not self._ctx_warned:
                self._ctx_warned = True
                status["warning"] = True
        else:
            self._ctx_warned = False
        self.on_context(status)
        return status


def _fmt_window(n: int) -> str:
    return f"{n // 1000}k" if n >= 1000 else str(n)


def switch_model(loop: Any, config: Any, name: str, source: str = "command") -> dict[str, Any]:
    """Make ``name`` the model of the next request: the config's ``liteLLM.model``, the client's ``default_model``
    (when it has one), then the context recomputed against the new window (``loop.report_context()``, which also
    calls ``on_context``). ``loop`` may be any object; what it lacks is skipped.

    Returns ``{"model", "context", "error"}``: ``context`` = the status ``report_context`` returned (None when the
    loop has none or it failed), ``error`` = "context estimate failed: ..." or None. The model is switched even
    when the estimate fails. An empty name raises ValueError and changes nothing.

    A real change (the old model differs) publishes ``model_changed`` after the context is recomputed, so its payload
    carries the new model's ``window`` and ``threshold``. ``source``: command | config | resume.
    """
    if not name:
        raise ValueError("empty model name")
    name_of = getattr(loop, "_model_name", None)
    old = str((name_of() if callable(name_of) else "") or config.get("liteLLM.model", "") or "")
    config.set("liteLLM.model", name)
    llm = getattr(loop, "llm", None)
    if llm is not None and hasattr(llm, "default_model"):
        llm.default_model = name
    result: dict[str, Any] = {"model": name, "context": None, "error": None}
    report = getattr(loop, "report_context", None)
    if callable(report):
        try:
            status = report()
            result["context"] = status if isinstance(status, dict) else None
        except Exception as exc:
            result["error"] = f"context estimate failed: {exc}"
    if old != name:
        announce_model_change(loop, old, name, source, result["context"])
    return result


def attach_stored(loop: Any, store: Any, config: Any) -> list[Any]:
    """Load a stored session into ``loop`` (``store`` may be None) and publish ``model_changed`` when it was started
    with another model; returns the stored messages."""
    loaded = store.load_messages() if store is not None else []
    if loaded:
        loop.state.messages = list(loaded)
        announce_resume(loop, store, config)
    return loaded


def announce_resume(loop: Any, store: Any, config: Any) -> None:
    """A resumed session started with another model than the current one: publish ``model_changed`` (source
    "resume"). The model itself is not switched. Quietly does nothing when the store has no model record."""
    meta = getattr(store, "meta", None)
    try:
        stored = str((meta() or {}).get("model") or "") if callable(meta) else ""
    except Exception:
        stored = ""
    current = str(config.get("liteLLM.model", "") or "")
    if stored and current and stored != current:
        announce_model_change(loop, stored, current, "resume")


def announce_model_change(loop: Any, old: str, new: str, source: str, context: Any = None) -> None:
    """Publish ``model_changed`` (from_model, to_model, source, window, threshold) when ``loop`` can publish."""
    if not hasattr(loop, "hook_engine"):
        return
    window = threshold = None
    try:
        window = int(loop.context_window())
        threshold = int(loop.compact_threshold())
    except Exception:  # a failed estimate is reported by switch_model itself
        pass
    publish(loop, HookEvent.MODEL_CHANGED, from_model=old, to_model=new, source=source,
            window=window, threshold=threshold)
