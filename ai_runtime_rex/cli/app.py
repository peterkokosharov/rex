# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, opencode/iceman-free
# Licensed under MIT License
"""``RexApp``: menu bar (unbuilt items say "<item>: not implemented yet"), status line, Alt-X, and with a ``launcher``
the chat window (``chat.py``; the engine runs as a ``--jsonl`` child). Rex > Sysinfo shows ``rex sysinfo``.

The menu is a plain table here; step T12 replaces it with the ``CommandSpec`` table of ``cli/commands.py``.
"""

from __future__ import annotations

from typing import Optional

from py_vision_free import CMD_USER, Application, Command, Rect
from py_vision_free.events import Event
from py_vision_free.widgets import MenuBar, MenuItem, StatusItem, StatusLine, SubMenu
from py_vision_free.widgets.msgbox import message_box

from .chat import ChatController
from .chat_view import build_chat
from ai_runtime_rex.appkit.engine_child import ChatOptions, ChildLauncher

# Commands of later steps; selectable, they answer "not implemented yet" (never greyed out without a reason).
CM_ABOUT = CMD_USER + 1
CM_DOCTOR = CMD_USER + 2
CM_COPY = CMD_USER + 3
CM_FIND = CMD_USER + 4
CM_RESET = CMD_USER + 5
CM_CONTEXT = CMD_USER + 6
CM_STOP = CMD_USER + 7
CM_MODEL = CMD_USER + 8
CM_MODELS = CMD_USER + 9
CM_KIKO_MODELS = CMD_USER + 10
CM_KIKO_DOCTOR = CMD_USER + 11
CM_KIKO_COSTS = CMD_USER + 12
CM_SHELL = CMD_USER + 13
CM_ALLOW = CMD_USER + 14
CM_SETTINGS = CMD_USER + 15
CM_HELP = CMD_USER + 16
CM_KEYS = CMD_USER + 17
BUILT = (CM_RESET, CM_STOP)  # chat commands that work now (C1)
LATER = tuple(c for c in range(CMD_USER + 1, CMD_USER + 18) if c not in BUILT)
CM_SYSINFO = CMD_USER + 18  # enabled: where this rex runs (rex sysinfo in a dialog)
SYSINFO_FOOTER = "Hints only: never use them for a security decision."

# (menu title, [(item text, command, shortcut reminder)]); "-" is a separator. Order and hotkeys of design 3.x:
# Alt-R Rex, Alt-E Edit, Alt-C Chat, Alt-M Model, Alt-K Kiko, Alt-T Tools, Alt-O Options, Alt-W Window, Alt-H Help.
MENUS: list[tuple[str, list[tuple[str, int, str]]]] = [
    ("▟▛", [("~A~bout", CM_ABOUT, ""), ("-", 0, ""), ("E~x~it", Command.QUIT, "Alt-X")]),
    ("~R~ex", [("~D~octor", CM_DOCTOR, ""), ("~S~ysinfo", CM_SYSINFO, "")]),
    ("~E~dit", [("~C~opy", CM_COPY, ""), ("~F~ind", CM_FIND, "")]),
    ("~C~hat", [("~R~eset", CM_RESET, ""), ("C~o~ntext", CM_CONTEXT, ""), ("~S~top", CM_STOP, "Esc")]),
    ("~M~odel", [("~S~witch model...", CM_MODEL, "F2"), ("~L~ist models", CM_MODELS, "")]),
    ("~K~iko", [("~M~odels", CM_KIKO_MODELS, ""), ("~D~octor", CM_KIKO_DOCTOR, ""), ("~C~osts", CM_KIKO_COSTS, "")]),
    ("~T~ools", [("~S~hell", CM_SHELL, ""), ("~A~llow buffer", CM_ALLOW, "")]),
    ("~O~ptions", [("~S~ettings...", CM_SETTINGS, "")]),
    ("~W~indow", [("~T~ile", Command.TILE, ""), ("C~a~scade", Command.CASCADE, ""), ("~N~ext", Command.NEXT, "F6"),
                  ("~Z~oom", Command.ZOOM, "F5"), ("~C~lose", Command.CLOSE, "")]),
    ("~H~elp", [("~C~ontents", CM_HELP, "F1"), ("~K~eys", CM_KEYS, "")]),
]


def item_name(command: int) -> str:
    """Menu text of COMMAND without the ~ hotkey marks and ``...`` (for "<item>: not implemented yet")."""
    for _, items in MENUS:
        for text, cmd, _ in items:
            if cmd == command:
                return text.replace("~", "").rstrip(".")
    return f"command {command}"


def menu_bar(width: int) -> MenuBar:
    """The menu bar built from ``MENUS``."""
    menus: list[SubMenu | MenuItem] = []
    for title, items in MENUS:
        menus.append(SubMenu(title, [MenuItem(text, command, shortcut=shortcut) if text != "-" else MenuItem("-")
                                     for text, command, shortcut in items]))
    return MenuBar(Rect(0, 0, width, 1), menus)


def status_line(width: int, height: int) -> StatusLine:
    """Key hints at the bottom row (indicator segments come with step T7)."""
    return StatusLine(Rect(0, height - 1, width, height), [
        StatusItem("~Alt-X~ Exit", "Alt+X", Command.QUIT),
        StatusItem("~F10~ Menu", "F10", Command.MENU),
    ])


class RexApp(Application):
    """The rex application: menu bar, desktop, status line and (with a launcher) the chat."""

    def __init__(self, terminal, launcher: Optional[ChildLauncher] = None, theme: str = "classic") -> None:
        self.launcher = launcher
        self.chat: Optional[ChatController] = None
        super().__init__(terminal, theme)

    def setup(self) -> None:
        w, h = self.screen.width, self.screen.height
        self.set_menu_bar(menu_bar(w))
        self.set_status_line(status_line(w, h))
        if self.launcher is not None:
            views = build_chat(self.desktop.bounds)
            self.desktop.insert(views.window)
            views.window.zoom()  # stays zoomed: it follows the terminal size
            self.desktop.focus_child(views.window)
            self.chat = ChatController(self, views, self.status_line, self.launcher)

    def run(self) -> None:
        """Run the loop; the engine child is stopped when it ends."""
        if self.chat is not None:
            self.chat.start()
        try:
            super().run()
        finally:
            if self.chat is not None:
                self.chat.close()

    def show_sysinfo(self) -> None:
        """Rex > Sysinfo: the ``rex sysinfo`` rows (channel ``tui``) in a message box."""
        from .sysinfo import gather, lines
        try:
            rows = [row[2:] for row in lines(gather(channel="tui"))[1:]]
            text = "\n".join(rows + ["", SYSINFO_FOOTER])
        except Exception as exc:  # a hint must never take the UI down
            text = f"Sysinfo failed: {type(exc).__name__}: {exc}"
        message_box(self, text, "Sysinfo")

    def handle_own_command(self, ev: Event) -> None:
        if ev.command == CM_SYSINFO:
            ev.clear()
            self.show_sysinfo()
        elif ev.command == CM_STOP and self.chat is not None:
            ev.clear()
            self.chat.stop()
        elif ev.command == CM_RESET and self.chat is not None:
            ev.clear()
            self.chat.reset()
        elif ev.command in LATER or ev.command in BUILT:
            ev.clear()
            message_box(self, f"{item_name(ev.command)}: not implemented yet", "Not implemented")
        else:
            super().handle_own_command(ev)


def run_app(opts: Optional[ChatOptions] = None) -> int:
    """Open the real terminal and run until Alt-X or /exit; returns the exit code."""
    from py_vision_free.platform import open_terminal

    from .launch import probe, show_config
    launcher = ChildLauncher(opts or ChatOptions(), lambda: show_config()[0], probe)
    RexApp(open_terminal(), launcher).run()  # the backend detects the colour depth itself
    return 0
