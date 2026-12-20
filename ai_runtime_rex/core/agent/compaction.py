# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Compaction of the shared context, auto (before a request) and manual (``AgentLoop.compact_now``).

Both run through ``compact``: ``pre_compaction`` fires, the messages are replaced, the start context is put back
(``startctx.reinject``), ``post_compaction`` fires. Nothing fires when there is nothing to compact.
"""

from __future__ import annotations

from typing import Any

from ..hooks import HookEvent
from ..hooks.events import publish
from .context import compact_messages, context_tokens
from .startctx import reinject


def compact(loop: Any, trigger: str = "auto") -> bool:
    """Compact ``loop.state.messages``; ``trigger`` is "auto" (above the threshold) or "manual" (half of the
    messages' tokens are kept as the target, whatever the threshold). Returns True when the context changed."""
    overhead = loop.overhead_tokens()
    threshold = loop.compact_threshold()
    before = context_tokens(loop.state.messages)
    if trigger == "manual":
        threshold = before // 2 + overhead
    compacted, changed = compact_messages(loop.state.messages, threshold, overhead=overhead)
    if not changed:
        return False
    publish(loop, HookEvent.PRE_COMPACTION, trigger=trigger, tokens_before=before,
            messages_before=len(loop.state.messages), threshold=threshold)
    loop.state.messages = reinject(loop, compacted)
    loop._ctx_warned = False
    after = context_tokens(loop.state.messages)
    publish(loop, HookEvent.POST_COMPACTION, trigger=trigger, tokens_before=before, tokens_after=after,
            messages_after=len(loop.state.messages), threshold=threshold)
    text = f"Context compacted: {after} tokens, threshold {threshold}"
    loop._notify("info", text, f"[{text}]")
    return True


def compact_report(loop: Any) -> str:
    """Run a manual compaction and say what happened, in one line (the REPL's /compact)."""
    if loop is None:
        return "No conversation yet."
    return "Context compacted." if loop.compact_now() else "Nothing to compact."
