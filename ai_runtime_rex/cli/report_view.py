# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""A scrollable text window for the output of Doctor, Sysinfo, Auto and Help in ``rex cli`` (plain text, no markdown)."""

from __future__ import annotations

from typing import Any

from py_vision_free import Rect
from py_vision_free.views import Grow
from py_vision_free.widgets import ScrollBar, TranscriptView
from py_vision_free.window import Window


def show_report(app: Any, title: str, text: str) -> Window:
    """Open a window filling most of the desktop with TEXT (PgUp/PgDn, arrows and the mouse wheel scroll)."""
    w, h = max(20, app.desktop.bounds.width - 4), max(6, app.desktop.bounds.height - 2)
    win = Window(Rect(2, 1, 2 + w, 1 + h), title, closeable=True, resizable=True, movable=True, tileable=True)
    bar = ScrollBar(Rect(w - 1, 1, w, h - 1), ScrollBar.VERTICAL)
    bar.grow_mode = Grow.LO_X | Grow.HI_X | Grow.HI_Y
    view = TranscriptView(Rect(1, 1, w - 1, h - 1), bar, {})
    view.grow_mode = Grow.HI_X | Grow.HI_Y
    view.append_entry("user", text=text, header=title)
    for child in (bar, view):
        win.insert(child)
    win.focus_child(view)
    app.desktop.insert(win)
    app.desktop.focus_child(win)
    return win
