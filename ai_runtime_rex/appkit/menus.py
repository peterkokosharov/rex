# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The menu tree of every rex front-end, as DATA (UI-neutral, stdlib only): ``rex cli`` renders it now, ``rex ui``
and ``rex web`` render the same definition later. Item ids are strings; a renderer maps them to its own commands.

The ``Rex`` menu is built from ``modes`` (one item per mode, ``rt`` and ``cli`` left out: they are the engine and
this UI itself), so a new mode shows up in every front-end without a second edit. Hotkeys are marked ``~x~``.
Planned (not built) items answer ``unbuilt_text`` and can be hidden with ``[ui] hide_unbuilt = yes``.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import modes

SEPARATOR = "-"


@dataclass(frozen=True)
class Item:
    text: str            # menu text with ~hotkey~ marks; "-" = separator
    id: str              # stable command name; the mode name for the Rex menu
    shortcut: str = ""   # reminder only, e.g. "F2"


@dataclass(frozen=True)
class Menu:
    title: str           # with ~hotkey~ mark
    id: str
    items: tuple[Item, ...]


SYSTEM = Menu("▟▛", "system", (Item("~A~bout", "about"), Item(SEPARATOR, SEPARATOR), Item("E~x~it", "exit", "Alt-X")))
#: (mode, menu text) of the Rex menu, in the owner's order; ids = the mode names of ``modes.STATUS`` minus rt and cli.
REX_ITEMS = (("doctor", "~D~octor"), ("sysinfo", "~S~ysinfo"), ("autodiscovery", "~A~uto (autodiscovery)"),
             ("wizard", "~W~izard"), ("llmproxy", "~L~lmproxy"), ("mcp-server", "~M~CP server"), ("web", "We~b~"),
             ("ui", "~U~I"), ("help", "~H~elp"))
REX = Menu("~R~ex", "rex", tuple(Item(text, mode) for mode, text in REX_ITEMS))
OTHERS = (
    Menu("~E~dit", "edit", (Item("~C~opy", "copy"), Item("~F~ind", "find"))),
    Menu("~C~hat", "chat", (Item("~R~eset", "reset"), Item("C~o~ntext", "context"), Item("~S~top", "stop", "Esc"))),
    Menu("~M~odel", "model", (Item("~S~witch model...", "model", "F2"), Item("~L~ist models", "models"))),
    Menu("~K~iko", "kiko", (Item("~M~odels", "kiko-models"), Item("~D~octor", "kiko-doctor"),
                            Item("~C~osts", "kiko-costs"))),
    Menu("~T~ools", "tools", (Item("~S~hell", "shell"), Item("~A~llow buffer", "allow"))),
    Menu("~O~ptions", "options", (Item("~S~ettings...", "settings"),)),
    Menu("~W~indow", "window", (Item("~T~ile", "tile"), Item("C~a~scade", "cascade"), Item("~N~ext", "next", "F6"),
                                Item("~Z~oom", "zoom", "F5"), Item("~C~lose", "close"))),
    Menu("~H~elp", "help", (Item("~C~ontents", "contents", "F1"), Item("~K~eys", "keys"))),
)
MENUS: tuple[Menu, ...] = (SYSTEM, REX, *OTHERS)
#: Ids that work today; every other item answers "not implemented yet" (planned modes: with their PLANNED text).
BUILT = frozenset({"about", "exit", "doctor", "sysinfo", "autodiscovery", "help", "reset", "stop", "settings",
                   "tile", "cascade", "next", "zoom", "close"})
#: About box rows (label, key of the values ``appkit.sysinfo.about_values`` returns), in order.
ABOUT_FIELDS = (("rex", "version"), ("machine", "machine"), ("cpu / ram", "cpu_ram"), ("user language", "language"),
                ("user environment", "environment"), ("backend", "backend"), ("model", "model"),
                ("tools found", "tools"), ("last full scan", "last_full_scan"))
#: Status line segments, in priority order (the last one is dropped first when the terminal is narrow).
STATUS_FIELDS = ("state", "ctx", "backend", "model")


#: Built modes the terminal UI cannot start itself yet: the item answers with this text (``rex web`` works in a shell).
UI_UNBUILT = {"web": f"web: {modes.NOT_IMPLEMENTED} in the terminal UI; run `rex web` in a shell"}


def menus(hide_unbuilt: bool = False) -> tuple[Menu, ...]:
    """The tree; with ``hide_unbuilt`` the unbuilt planned modes of the Rex menu are left out."""
    if not hide_unbuilt:
        return MENUS
    keep = tuple(i for i in REX.items if i.id not in modes.PLANNED and i.id not in UI_UNBUILT)
    return tuple(Menu(m.title, m.id, keep) if m is REX else m for m in MENUS)


def is_built(item_id: str) -> bool:
    return item_id in BUILT


def unbuilt_text(item_id: str, text: str = "") -> str:
    """The answer of an item that is not built: the PLANNED text of a mode, else ``"<item>: not implemented yet"``."""
    if item_id in UI_UNBUILT:
        return UI_UNBUILT[item_id]
    if item_id in modes.PLANNED:
        return modes.not_implemented_text(item_id)
    return f"{text.replace('~', '').rstrip('.') or item_id}: {modes.NOT_IMPLEMENTED}"


def item_text(menu: Menu, item_id: str) -> str:
    return next((i.text for i in menu.items if i.id == item_id), item_id)
