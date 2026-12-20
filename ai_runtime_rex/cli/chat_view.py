# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The views of the chat window (design 1.1): transcript on top, a titled rule, the prompt at the bottom. Views only
draw and call back; ``chat.py`` decides. Grow modes keep the shape when the terminal is resized."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from py_vision_free import Rect
from py_vision_free.events import Event, EventKind, Mod
from py_vision_free.screen import DrawContext
from py_vision_free.text import cut_to_width
from py_vision_free.views import Grow, View
from py_vision_free.widgets import MarkdownRenderer, ScrollBar, TranscriptView
from py_vision_free.widgets.history import HistoryStore
from py_vision_free.widgets.prompt import PromptMemo
from py_vision_free.window import Window

PROMPT_ROWS = 3
RULE_HINT = " Enter send · Alt+Enter newline · Esc / Ctrl+C stop · PgUp/PgDn scroll "


class Rule(View):
    """The divider row between transcript and prompt, with the prompt's keys in it."""

    def __init__(self, bounds: Rect) -> None:
        super().__init__(bounds)

    def draw(self, ctx: DrawContext) -> None:
        style = self.get_style("window")
        w = self.bounds.width
        ctx.fill(Rect(0, 0, w, 1), "─", style)
        ctx.write_text(1, 0, cut_to_width(RULE_HINT, max(0, w - 2)), style)


class ChatPrompt(PromptMemo):
    """Enter sends, Alt+Enter breaks the line; Esc, Ctrl+C (no selection) stop; PgUp/PgDn scroll the transcript."""

    def __init__(self, bounds: Rect, **kwargs: Any) -> None:
        super().__init__(bounds, **kwargs)
        self.on_stop: Optional[Callable[[], None]] = None
        self.on_scroll: Optional[Callable[[Event], None]] = None

    def handle_event(self, ev: Event) -> None:
        if ev.kind == EventKind.KEY:
            if ev.key == "Esc" and ev.mods == Mod.NONE and self.on_stop is not None:
                self.on_stop()
                ev.clear()
                return
            if ev.key == "C" and ev.mods == Mod.CTRL and self.selection is None and self.on_stop is not None:
                self.on_stop()
                ev.clear()
                return
            if ev.key in ("PageUp", "PgUp", "PageDown", "PgDn") and ev.mods == Mod.NONE \
                    and self.on_scroll is not None:
                self.on_scroll(ev)
                ev.clear()
                return
        super().handle_event(ev)


@dataclass
class ChatViews:
    """The window and the views the controller talks to."""
    window: Window
    transcript: TranscriptView
    prompt: ChatPrompt
    rule: Rule


def build_chat(desktop: Rect, title: str = "Chat") -> ChatViews:
    """A window filling DESKTOP (kept zoomed, so it follows the size) with transcript, rule and prompt."""
    w, h = desktop.width, desktop.height
    win = Window(Rect(0, 0, w, h), title, closeable=False, resizable=False, movable=False, tileable=False,
                 shadow=False)
    rule_y = h - PROMPT_ROWS - 2
    bar = ScrollBar(Rect(w - 1, 1, w, rule_y), ScrollBar.VERTICAL)
    bar.grow_mode = Grow.LO_X | Grow.HI_X | Grow.HI_Y
    transcript = TranscriptView(Rect(1, 1, w - 1, rule_y), bar, {"assistant": MarkdownRenderer()})
    transcript.grow_mode = Grow.HI_X | Grow.HI_Y
    rule = Rule(Rect(1, rule_y, w - 1, rule_y + 1))
    rule.grow_mode = Grow.LO_Y | Grow.HI_Y | Grow.HI_X
    prompt = ChatPrompt(Rect(1, rule_y + 1, w - 1, h - 1), history=HistoryStore(), history_id="chat")
    prompt.grow_mode = Grow.LO_Y | Grow.HI_Y | Grow.HI_X
    prompt.on_scroll = transcript.handle_event
    for view in (bar, transcript, rule, prompt):
        win.insert(view)
    win.focus_child(prompt)
    return ChatViews(win, transcript, prompt, rule)
