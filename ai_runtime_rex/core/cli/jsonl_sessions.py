# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Sessions for the JSONL bridge (``--jsonl --session ID`` / ``--continue``), kept apart so the bridge stays small.

Wire additions (all optional for a front-end; without the flags nothing is stored):

    rex -> UI:  ready     + "session": "<id>"                       (a store is open)
                {"type":"history","session":"<id>","messages":[{"role":"user|assistant|tool","text":"..."}]}
                                                                    (once after ready, when the session has messages)
                reset_ok  + "session": "<new id>"                   (a store is open: reset starts a new session)
                {"type":"sessions","items":[{"id","when","title","model","turns","size"}]}
                                                                    (answer to {"type":"command","name":"sessions"})

The conversation is saved after every chat request (also one that failed or was stopped). ``sessions`` lists the
sessions started in the current folder, newest first; empty ones are left out except the current one. A bad id
gives one ``error`` event after ``ready`` and the bridge runs without a store; so does ``--session ID`` of a
session that was started in another folder. Session files and ``history`` mask secret-looking values
(``mask_text``); ``history`` carries the newest HISTORY_ITEMS items.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from ai_runtime_rex.textmask import mask_bounded
from ..agent.context_status import announce_model_change
from ..agent.gate import TRUNCATED_MARK
from ..session import SessionStore, open_session, save_session, sessions_dir

HISTORY_ITEMS = 200        # the newest items a ``history`` event carries
HISTORY_TEXT = 20000       # characters per item, then "... (truncated)"


def history_items(messages: list[Any]) -> list[dict[str, str]]:
    """User and assistant text; an assistant's tool calls become one ``tool`` line with the tool names. Only the
    newest HISTORY_ITEMS items (a ``notice`` item says how many are left out); texts masked and cut."""
    items = _all_items(messages)
    cut = len(items) - HISTORY_ITEMS
    if cut > 0:
        items = [{"role": "notice", "text": f"... ({cut} earlier messages not shown)"}] + items[cut:]
    return items


def _all_items(messages: list[Any]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for msg in messages:
        role = getattr(msg, "role", "")
        if role not in ("user", "assistant"):
            continue
        calls = getattr(msg, "tool_calls", None) or []
        if calls:
            names = [str((getattr(c, "function", None) or {}).get("name") or "?") for c in calls]
            items.append({"role": "tool", "text": ", ".join(names)})
        text = getattr(msg, "content", None)
        if isinstance(text, str) and text:
            text = mask_bounded(text)    # the full text first (a secret may straddle the cut), then the cut
            if len(text) > HISTORY_TEXT:
                text = text[:HISTORY_TEXT] + "\n" + TRUNCATED_MARK
            items.append({"role": role, "text": text})
    return items


def _same_folder(a: str, b: str) -> bool:
    return bool(a) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class JsonlSessions:
    """The session store of one bridge (None without ``--session`` / ``--continue``)."""

    def __init__(self, config: Any, session: Optional[str] = None, continue_last: bool = False) -> None:
        self.config = config
        self.store: Optional[SessionStore] = None
        self.error = ""
        self._loaded: list[Any] = []
        try:
            self.store = open_session(config, session, continue_last)
        except (ValueError, OSError) as exc:
            self.error = str(exc)
        if self.store is not None and session and not _same_folder(str(self.store.meta().get("cwd", "")),
                                                                    os.getcwd()):
            self.error = f"session {session} belongs to another folder; resume it there"
            self.store = None

    def attach(self, loop: Any) -> list[dict[str, str]]:
        """Put the stored messages into ``loop``; returns the history items to send (empty for a new session)."""
        if self.store is None:
            return []
        loaded = self.store.load_messages()
        state = getattr(loop, "state", None)
        if loaded and state is not None:
            state.messages = list(loaded)
        self._loaded = list(getattr(state, "messages", None) or [])
        stored = str(self.store.meta().get("model") or "")
        current = str(self.config.get("liteLLM.model", "") or "")
        if loaded and stored and current and stored != current:  # resumed with another model than it was started with
            announce_model_change(loop, stored, current, "resume")
        return history_items(loaded)

    def ready_fields(self) -> dict[str, str]:
        return {"session": self.store.id} if self.store is not None else {}

    def save(self, loop: Any) -> str:
        """Store what the last request added; returns an error text ("" when fine or without a store)."""
        state = getattr(loop, "state", None)
        if self.store is None or state is None:
            return ""
        messages = list(getattr(state, "messages", None) or [])
        try:
            save_session(self.store, self._loaded, messages)
        except Exception as exc:  # a save problem must never end the bridge (it runs in the chat's finally)
            return f"session not saved: {exc}"
        self._loaded = messages
        return ""

    def reset(self) -> dict[str, str]:
        """After ``reset``: a new session in the same folder (``reset_ok`` fields)."""
        if self.store is None:
            return {}
        self.store = SessionStore(self.store.directory, model=str(self.config.get("liteLLM.model", "")))
        self._loaded = []
        return {"session": self.store.id}

    def listing(self) -> list[dict[str, Any]]:
        """This folder's sessions for the ``sessions`` event, newest first."""
        current = self.store.id if self.store is not None else None
        here = os.getcwd()
        items = []
        for info in SessionStore.list_sessions(sessions_dir(self.config)):
            if not _same_folder(info.cwd, here) or (info.messages == 0 and info.id != current):
                continue
            try:
                size = info.path.stat().st_size
            except OSError:
                size = 0
            items.append({"id": info.id, "when": info.updated, "title": info.title, "model": info.model,
                          "turns": info.turns, "size": size})
        return items
