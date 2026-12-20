#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Windows: put the install folder on the user's PATH (HKCU\\Environment, value Path) and take it off again.

    python -I winpath.py add DEST      add DEST when it is not on the user PATH yet; DEST/.ai-rex-path records it
    python -I winpath.py remove DEST   remove the entry only when DEST/.ai-rex-path says this installer added it

Python standard library only (winreg, no setx: setx cuts long values at 1024 characters). The value keeps its type
(REG_EXPAND_SZ stays expandable). After a change it tells running programs (WM_SETTINGCHANGE); terminals that are
already open, and IDEs such as IntelliJ or VS Code, see the new PATH only after a restart.
install_ai_rex.py loads this file by path and copies it into the install folder for DEST/uninstall.cmd.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable, Optional

RECORD = ".ai-rex-path"
REG_SZ, REG_EXPAND_SZ = 1, 2


class UserEnvironment:
    """The real layer: HKCU\\Environment\\Path. Tests pass a fake with the same four methods."""

    def read(self) -> tuple[str, int]:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            try:
                value, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return "", REG_EXPAND_SZ
        return str(value), int(kind)

    def write(self, value: str, kind: int) -> None:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, kind, value)

    def delete(self) -> None:
        """Remove the Path value (nothing left in it); a value that is already gone is fine."""
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, "Path")
            except FileNotFoundError:
                pass

    def announce(self) -> None:
        """WM_SETTINGCHANGE "Environment" to all top windows, so Explorer starts new programs with the new PATH."""
        import ctypes
        result = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000,
                                                 ctypes.byref(result))


def _norm(entry: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expandvars(entry.strip().strip('"')))).rstrip("\\/")


def entries(value: str) -> list[str]:
    return [e for e in value.split(";") if e.strip()]


def contains(value: str, folder: str) -> bool:
    want = _norm(folder)
    return any(_norm(e) == want for e in entries(value))


def add(dest: Path, env: Any) -> bool:
    """Append DEST to the user PATH when missing and record it. True = added now."""
    folder = str(dest.resolve())
    value, kind = env.read()
    if contains(value, folder):
        return False
    record = dest / RECORD
    record.write_text(folder + "\n", encoding="utf-8")  # first: a written entry is never left without its record
    try:
        env.write(";".join([*entries(value), folder]), kind if kind in (REG_SZ, REG_EXPAND_SZ) else REG_EXPAND_SZ)
    except BaseException:
        record.unlink(missing_ok=True)
        raise
    env.announce()
    return True


def remove(dest: Path, env: Any) -> Optional[str]:
    """Take the recorded entry off the user PATH (only what add() put there). Returns the removed entry or None."""
    record = dest / RECORD
    if not record.is_file():
        return None
    folder = record.read_text(encoding="utf-8").strip()
    value, kind = env.read()
    kept = [e for e in entries(value) if _norm(e) != _norm(folder)]
    if len(kept) == len(entries(value)):
        record.unlink()
        return None
    if kept:
        env.write(";".join(kept), kind)
    else:
        env.delete()
    record.unlink()  # after the registry change: a failed write keeps the record, so uninstall can try again
    env.announce()
    return folder


def _ask_yes(question: str, ask: Callable[[str], str]) -> bool:
    try:
        return ask(question).strip().lower() in ("", "y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def setup(dest: Path, mode: str, env: Any = None, out: Any = None, ask: Callable[[str], str] = input,
          interactive: Optional[bool] = None) -> bool:
    """The install step. MODE: yes (--path), no (--no-path) or ask (one [Y/n] question; no terminal: no change).
    Prints what it did. True = DEST was added now."""
    out = out or sys.stdout
    env = env or UserEnvironment()
    folder = str(dest.resolve())
    if contains(env.read()[0], folder):
        print(f"PATH:      {folder} is already on your user PATH", file=out)
        return False
    if mode == "no":
        print(f"PATH:      not changed (--no-path); run {folder}\\rex.cmd by its full path", file=out)
        return False
    if mode == "ask":
        if interactive is None:
            interactive = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
        if not interactive:
            print(f"PATH:      not changed (no terminal to ask). To type rex from any folder, install again "
                  f"with --path, or run {folder}\\rex.cmd by its full path", file=out)
            return False
        if not _ask_yes(f"Add {folder} to your user PATH, so rex works from any folder? [Y/n] ", ask):
            print("PATH:      not changed", file=out)
            return False
    add(dest, env)
    print(f"PATH:      added {folder} to your user PATH (HKCU\\Environment). Open a new terminal; restart IntelliJ "
          "or VS Code so their terminals see it. Uninstall takes it off again.", file=out)
    return True


def setup_or_report(dest: Path, mode: str) -> bool:
    """setup() for the installer: the files are installed already, so a registry or ctypes failure is one line."""
    try:
        return setup(dest, mode)
    except (OSError, AttributeError, ImportError) as exc:
        print(f"PATH: not changed ({exc})")
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("add", "remove"):
        print("usage: winpath.py add|remove DEST", file=sys.stderr)
        return 2
    dest = Path(argv[1])
    if argv[0] == "add":
        print("added" if add(dest, UserEnvironment()) else "already on PATH")
    else:
        gone = remove(dest, UserEnvironment())
        if gone:
            print(f"Removed {gone} from the user PATH")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
