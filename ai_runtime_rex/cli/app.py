# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, opencode/iceman-free
# Licensed under MIT License
"""``RexApp``: menu bar (unbuilt items say "<item>: not implemented yet"), status line, Alt-X, and with a ``launcher``
the chat window (``chat.py``; the engine runs as a ``--jsonl`` child). Rex > Sysinfo shows ``rex sysinfo``.

The menu is a plain table here; step T12 replaces it with the ``CommandSpec`` table of ``cli/commands.py``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, cast

from py_vision_free import CMD_USER, Application, Command, Rect
from py_vision_free.events import Event
from py_vision_free.widgets import MenuBar, MenuItem, StatusItem, StatusLine, SubMenu
from py_vision_free.widgets.msgbox import message_box

from ai_runtime_rex.appkit import menus
from ai_runtime_rex.appkit.uiconfig import ui_settings
from .chat import ChatController
from .chat_view import build_chat
from .report_view import show_report
from ai_runtime_rex.appkit.engine_child import ChatOptions, ChildLauncher

# The menu tree is DATA in appkit.menus (shared by every front-end); here it only gets the toolkit's command numbers.
WINDOW_COMMANDS = {"tile": Command.TILE, "cascade": Command.CASCADE, "next": Command.NEXT, "zoom": Command.ZOOM,
                   "close": Command.CLOSE, "exit": Command.QUIT}
SYSINFO_FOOTER = "Hints only: never use them for a security decision."


def _command_numbers() -> dict[str, int]:
    """item id -> command number: a window or quit command of the toolkit, else a user command (stable order)."""
    numbers: dict[str, int] = dict(WINDOW_COMMANDS)
    for menu in menus.MENUS:
        for item in menu.items:
            if item.id != menus.SEPARATOR and item.id not in numbers:
                numbers[item.id] = CMD_USER + 1 + len(numbers) - len(WINDOW_COMMANDS)
    return numbers


COMMANDS = _command_numbers()
IDS = {number: item_id for item_id, number in COMMANDS.items()}
# Names for the commands the tests and the chat controller use; LATER = every user command that is not built yet.
CM_ABOUT, CM_DOCTOR, CM_SYSINFO, CM_STOP, CM_RESET = (COMMANDS[i] for i in ("about", "doctor", "sysinfo", "stop", "reset"))
CM_FIND, CM_MODEL, CM_SETTINGS = (COMMANDS[i] for i in ("find", "model", "settings"))
LATER = tuple(n for i, n in COMMANDS.items() if i not in WINDOW_COMMANDS and not menus.is_built(i))
SETTINGS_NOTE = "Editing settings is not implemented yet: change [ui] and [backend] in rex.config by hand."


def build_menus(hide_unbuilt: bool = False) -> list[tuple[str, list[tuple[str, int, str]]]]:
    """The appkit menu tree as (title, [(text, command, shortcut)]) rows for the toolkit's menu bar."""
    return [(m.title, [(i.text, COMMANDS.get(i.id, 0), i.shortcut) for i in m.items]) for m in menus.menus(hide_unbuilt)]


MENUS = build_menus()


def item_name(command: int) -> str:
    """Menu text of COMMAND without the ~ hotkey marks and ``...`` (for "<item>: not implemented yet")."""
    for menu in menus.MENUS:
        for item in menu.items:
            if COMMANDS.get(item.id) == command:
                return item.text.replace("~", "").rstrip(".")
    return f"command {command}"


def menu_bar(width: int, hide_unbuilt: bool = False) -> MenuBar:
    """The menu bar built from the appkit menu tree."""
    bar: list[SubMenu | MenuItem] = []
    for title, items in build_menus(hide_unbuilt):
        bar.append(SubMenu(title, [MenuItem(text, command, shortcut=shortcut) if text != "-" else MenuItem("-")
                                   for text, command, shortcut in items]))
    return MenuBar(Rect(0, 0, width, 1), bar)


def status_line(width: int, height: int) -> StatusLine:
    """Key hints at the bottom row (indicator segments come with step T7)."""
    return StatusLine(Rect(0, height - 1, width, height), [
        StatusItem("~Alt-X~ Exit", "Alt+X", Command.QUIT),
        StatusItem("~F10~ Menu", "F10", Command.MENU),
    ])


class RexApp(Application):
    """The rex application: menu bar, desktop, status line and (with a launcher) the chat."""

    def __init__(self, terminal: Any, launcher: Optional[ChildLauncher] = None, theme: str = "classic") -> None:
        self.launcher = launcher
        self.chat: Optional[ChatController] = None
        super().__init__(terminal, theme)

    def setup(self) -> None:
        w, h = self.screen.width, self.screen.height
        self.set_menu_bar(menu_bar(w, ui_settings()["hide_unbuilt"]))
        self.set_status_line(status_line(w, h))
        if self.launcher is not None:
            views = build_chat(self.desktop.bounds)
            self.desktop.insert(views.window)
            views.window.zoom()  # stays zoomed: it follows the terminal size
            self.desktop.focus_child(views.window)
            self.chat = ChatController(self, views, cast(StatusLine, self.status_line), self.launcher)

    def run(self) -> None:
        """Run the loop; the engine child is stopped when it ends."""
        if self.chat is not None:
            self.chat.start()
        try:
            super().run()
        finally:
            if self.chat is not None:
                self.chat.close()

    def show_text(self, title: str, make: Callable[[], str]) -> None:
        """Run MAKE() -> text and show it in a scrollable window; a failure is shown, never raised."""
        try:
            text = make()
        except Exception as exc:  # a hint must never take the UI down
            text = f"{title} failed: {type(exc).__name__}: {exc}"
        show_report(self, title, text)

    def run_item(self, item_id: str) -> None:
        """One menu item by its appkit id: built ones run, the others answer "not implemented yet"."""
        from . import actions
        make = actions.TEXTS.get(item_id)
        if item_id == "stop" and self.chat is not None:
            self.chat.stop()
        elif item_id == "reset" and self.chat is not None:
            self.chat.reset()
        elif item_id == "about":
            message_box(self, "\n".join(actions.about()), "About")
        elif item_id == "settings":
            message_box(self, "\n".join(actions.settings_lines() + ["", SETTINGS_NOTE]), "Settings")
        elif make is not None:
            self.show_text(item_id.capitalize(), make)
        else:
            message_box(self, menus.unbuilt_text(item_id, item_name(COMMANDS.get(item_id, 0))), "Not implemented")

    def handle_own_command(self, ev: Event) -> None:
        item_id = IDS.get(ev.command)
        if item_id is not None and item_id not in WINDOW_COMMANDS:
            ev.clear()
            self.run_item(item_id)
        else:
            super().handle_own_command(ev)


def run_app(opts: Optional[ChatOptions] = None) -> int:
    """Open the real terminal and run until Alt-X or /exit; returns the exit code."""
    from py_vision_free.platform import open_terminal

    from ai_runtime_rex.appkit.uiconfig import ui_settings
    from .launch import probe, show_config
    launcher = ChildLauncher(opts or ChatOptions(), lambda: show_config()[0], probe)
    RexApp(open_terminal(), launcher, theme=ui_settings()["theme"]).run()  # the backend detects the colour depth itself
    return 0
