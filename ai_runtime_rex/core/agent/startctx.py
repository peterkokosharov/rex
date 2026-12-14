# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The start-of-session context: the standing rules (AGENTS.md) the model must keep for the whole session.

``build_start_context`` is the ONE builder. The system prompt takes the rules from it at session start, and after
every compaction (auto or manual) the loop puts the same text back into the conversation with ``reinject``, so a
compaction can never drop them. There is no second copy of the text.
"""

from __future__ import annotations

from typing import Any, Sequence

from ..llm import ChatMessage

REINJECT_MARK = "[Session rules, restored after compaction]"


def build_start_context(loop: Any) -> str:
    """The rules block of the session ('' when the session has none)."""
    return str(loop._instructions.section())


def is_reinjected(message: Any) -> bool:
    return getattr(message, "role", "") == "user" and str(getattr(message, "content", "") or "").startswith(REINJECT_MARK)


def reinject(loop: Any, messages: Sequence[ChatMessage]) -> list[ChatMessage]:
    """``messages`` with one fresh copy of the start context in front (an older copy is replaced, never piled up)."""
    kept = [m for m in messages if not is_reinjected(m)]
    text = build_start_context(loop)
    if not text.strip():
        return kept
    return [ChatMessage(role="user", content=f"{REINJECT_MARK}\n{text}")] + kept
