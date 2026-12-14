# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The start-of-session context: the standing rules (AGENTS.md) plus the text session_start subscribers returned.

``build_start_context`` is the ONE builder. The system prompt takes the start context from it, and after every
compaction (auto or manual) the loop puts the same text back into the conversation with ``reinject``. In rex the
system prompt travels with every request anyway; the re-injection exists for what a host or plug-in adds as a
message: a ``session_start`` subscriber that returns a string contributes it to the start context
(``loop.extra_start_context``), so it is in the prompt and is restored after a compaction too.
"""

from __future__ import annotations

from typing import Any, Sequence

from ..llm import ChatMessage

REINJECT_MARK = "[Session rules, restored after compaction]"
_NOTE_START = "[Context compacted:"


def build_start_context(loop: Any) -> str:
    """The start context of the session ('' when there is none): AGENTS.md rules, then the plug-in text."""
    parts = [str(loop._instructions.section())]
    parts += [t for t in getattr(loop, "extra_start_context", []) if t.strip()]
    return "\n".join(p for p in parts if p.strip())


def _strip(content: str) -> str:
    """``content`` without an earlier re-injected block: the block alone (starts with the mark) or at the end of
    the compaction note. Any other text, also a user's own text that mentions the mark, is left alone."""
    if content.startswith(REINJECT_MARK):
        return ""
    if content.startswith(_NOTE_START) and "\n\n" + REINJECT_MARK in content:
        return content[:content.index("\n\n" + REINJECT_MARK)]
    return content


def reinject(loop: Any, messages: Sequence[ChatMessage]) -> list[ChatMessage]:
    """``messages`` with one fresh copy of the start context: merged into the compaction note when there is one
    (one user message), else a message of its own in front. An older copy is replaced, never piled up."""
    kept: list[ChatMessage] = []
    for m in messages:
        text = getattr(m, "content", None)
        if getattr(m, "role", "") == "user" and isinstance(text, str) and _strip(text) != text:
            text = _strip(text)
            if not text:
                continue
            m = ChatMessage(role="user", content=text)
        kept.append(m)
    start = build_start_context(loop)
    if not start.strip():
        return kept
    block = f"{REINJECT_MARK}\n{start}"
    first = kept[0] if kept else None
    if first is not None and first.role == "user" and str(first.content or "").startswith(_NOTE_START):
        return [ChatMessage(role="user", content=f"{first.content}\n\n{block}")] + kept[1:]
    return [ChatMessage(role="user", content=block)] + kept
