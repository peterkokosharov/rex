# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The text behind the built Rex-menu items of ``rex cli`` (Doctor, Sysinfo, Auto, Help, About, Settings): the same
functions and engine as the commands ``rex doctor``, ``rex sysinfo``, ``rex auto`` and ``rex help``, returned as text
instead of printed, so the window shows exactly what the command prints."""

from __future__ import annotations

from typing import Callable

from ai_runtime_rex.appkit import inv_report, sysinfo
from ai_runtime_rex.appkit.uiconfig import ui_settings


def doctor() -> str:
    from . import launch
    rows, error = launch.show_config(timeout=3.0)
    return "\n".join(launch.doctor_lines(launch.look(), rows, error))


def sysinfo_text() -> str:
    from ai_runtime_rex.appkit import autodiscovery
    from . import sysinfo as cli_sysinfo
    snap, tail = cli_sysinfo.inventory_view(autodiscovery.Options())
    head = [row[2:] for row in cli_sysinfo.lines(cli_sysinfo.gather(channel="tui"))[1:]]
    return "\n".join([*head, "", *inv_report.report_lines(snap), *tail, "", "Hints only: never use them for a security decision."])


def auto() -> str:
    """The full scan (several seconds; the window opens when it is done)."""
    snap, note = sysinfo.refresh("full")
    return "\n".join([*inv_report.report_lines(sysinfo.scrub(snap)), note])


def help_text() -> str:
    from . import helptext, launch
    return helptext.overview(launch.look(), launch.version())


def about() -> list[str]:
    lines = sysinfo.about_lines()
    extra = ui_settings()["about_extra"]
    return lines + ([extra] if extra else [])


def settings_lines() -> list[str]:
    values = ui_settings()
    return [f"{key:<12} {values[key]}" for key in ("language", "theme", "hide_unbuilt", "backend", "model", "about_extra",
                                                    "config_file")]


#: Rex-menu item id -> function that returns the text of its window (the ids are the mode names).
TEXTS: dict[str, Callable[[], str]] = {"doctor": doctor, "sysinfo": sysinfo_text, "autodiscovery": auto,
                                       "help": help_text}
