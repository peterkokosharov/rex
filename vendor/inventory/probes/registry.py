# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Windows registry reader: all string values of every key matching a pattern (``*`` = any subkey)."""

from __future__ import annotations

import sys


def read_registry(pattern: str) -> list[dict[str, str]]:
    """Each match is a dict of its string values. HKLM then HKCU, 64- then 32-bit view.

    Never raises; returns ``[]`` off Windows or when nothing matches.
    """
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return []
    found: list[dict[str, str]] = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                _walk(winreg, hive, pattern.split("\\"), view, found)
            except Exception:  # noqa: BLE001 - a probe never raises
                continue
    return found


def _walk(winreg, base, parts: list[str], view: int, found: list[dict[str, str]]) -> None:
    if not parts:
        values = _values(winreg, base, view)
        if values:
            found.append(values)
        return
    head, rest = parts[0], parts[1:]
    if head != "*":
        try:
            with winreg.OpenKey(base, head, 0, winreg.KEY_READ | view) as key:
                _walk(winreg, key, rest, view, found)
        except OSError:
            pass
        return
    try:
        with winreg.OpenKey(base, "", 0, winreg.KEY_READ | view) as key:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, index)
                except OSError:
                    break
                index += 1
                _walk(winreg, key, [sub] + rest, view, found)
    except OSError:
        pass


def _values(winreg, base, view: int) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with winreg.OpenKey(base, "", 0, winreg.KEY_READ | view) as key:
            index = 0
            while True:
                try:
                    name, data, kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(data, str):
                    out[name or "(default)"] = data
    except OSError:
        pass
    return out
