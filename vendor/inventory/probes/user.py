# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""User language and the user environment (where the program runs right now).

Environment variables are reported as NAMES and booleans; a value is shown only for the allow-listed
harmless ones (``SHOW_VALUES``). Never IP addresses, host or user names. Every probe returns a dict
and never raises.
"""

from __future__ import annotations

import locale
import os
import shutil
import sys
from typing import Callable, Mapping

from .env import Env

#: Variables whose value is harmless and useful (terminal and locale kinds, never paths or names).
SHOW_VALUES = ("TERM", "TERM_PROGRAM", "TERMINAL_EMULATOR", "COLORTERM", "MSYSTEM", "WSL_DISTRO_NAME",
               "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "LC_TIME", "LC_NUMERIC", "LC_COLLATE")
#: Markers that are reported by name only (present or not).
MARKERS = ("WT_SESSION", "SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT", "TMUX", "STY", "CI", "NO_COLOR",
           "GITHUB_ACTIONS", "VSCODE_PID", "IDEA_INITIAL_DIRECTORY", "KUBERNETES_SERVICE_HOST", "PSModulePath",
           "PROMPT", "SHELL", "ComSpec", "VIRTUAL_ENV", "CONDA_DEFAULT_ENV")


class WinApi:
    """The few Windows calls the language probe needs (ctypes). A test passes a fake with the same methods."""

    def __init__(self) -> None:
        import ctypes
        self.k32, self.u32 = ctypes.windll.kernel32, ctypes.windll.user32
        self.ctypes = ctypes

    def _name(self, langid: int) -> str | None:
        buf = self.ctypes.create_unicode_buffer(85)
        return buf.value if self.k32.LCIDToLocaleName(langid, buf, 85, 0) else None

    def user_locale(self) -> str | None:
        buf = self.ctypes.create_unicode_buffer(85)
        return buf.value if self.k32.GetUserDefaultLocaleName(buf, 85) else None

    def ui_language(self) -> str | None:
        return self._name(self.k32.GetUserDefaultUILanguage())

    def console_cp(self) -> tuple[int, int]:
        return int(self.k32.GetConsoleOutputCP()), int(self.k32.GetConsoleCP())

    def keyboard_layouts(self) -> list[str]:
        count = self.u32.GetKeyboardLayoutList(0, None)
        arr = (self.ctypes.c_void_p * max(count, 1))()
        self.u32.GetKeyboardLayoutList(count, arr)
        names = []
        for hkl in arr[:count]:
            name = self._name((hkl or 0) & 0xFFFF)
            if name and name not in names:
                names.append(name)
        return names


def _safe(call: Callable[[], object]):
    try:
        return call()
    except Exception:  # noqa: BLE001 - a probe never raises
        return None


def language_facts(env: Env, *, winapi=None, stdout_encoding: str | None = None) -> dict:
    """OS UI language, user locale, keyboard layouts, console code page, UTF-8 state of stdout."""
    out: dict = {"user_locale": None, "ui_language": None, "keyboard_layouts": [], "console_cp": None,
                 "console_input_cp": None, "lang_env": {}, "stdout_encoding": None, "stdout_utf8": None,
                 "reply_language": None, "warnings": []}
    environ = env.environ
    out["lang_env"] = {k: environ[k] for k in SHOW_VALUES if k.startswith(("LANG", "LC_")) and environ.get(k)}
    if env.system == "windows":
        api = winapi
        if api is None and sys.platform == "win32":
            api = _safe(WinApi)
        if api is not None:
            out["user_locale"] = _safe(api.user_locale)
            out["ui_language"] = _safe(api.ui_language)
            cps = _safe(api.console_cp)
            if cps:
                out["console_cp"], out["console_input_cp"] = cps
            out["keyboard_layouts"] = _safe(api.keyboard_layouts) or []
    else:
        tag = next((environ[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if environ.get(k)), None)
        out["user_locale"] = out["ui_language"] = (tag.split(".")[0].replace("_", "-") if tag else None) or None
        if env.system == "darwin" and out["ui_language"] is None:
            out["ui_language"] = _safe(lambda: _mac_language(env))
    encoding = stdout_encoding if stdout_encoding is not None else (
        getattr(sys.stdout, "encoding", None) or locale.getpreferredencoding(False))
    out["stdout_encoding"] = encoding
    out["stdout_utf8"] = bool(encoding) and encoding.lower().replace("-", "").replace("_", "") == "utf8"
    ui = out["ui_language"] or out["user_locale"]
    out["reply_language"] = ui.split("-")[0].lower() if ui else None
    if not out["stdout_utf8"]:
        out["warnings"].append("stdout-not-utf8")
    if out["console_cp"] is not None and out["console_cp"] != 65001:
        out["warnings"].append("console-code-page-not-utf8")
    return out


def _mac_language(env: Env) -> str | None:
    result = env.runner(["defaults", "read", "-g", "AppleLanguages"], 2.0)
    for token in result.stdout.replace('"', " ").replace(",", " ").split():
        if token[:2].isalpha():
            return token
    return None


def _truthy(value: str | None) -> bool:
    return bool(value) and value.lower() not in ("0", "false", "no", "")


def environment_facts(env: Env, *, term_size: tuple[int, int] | None = None, is_tty: bool | None = None,
                      in_container: bool | None = None) -> dict:
    """Where this program runs right now. Booleans and allow-listed values only."""
    e: Mapping[str, str] = env.environ
    flag = {
        "windows_terminal": "WT_SESSION" in e,
        "jetbrains_terminal": e.get("TERMINAL_EMULATOR", "").startswith("JetBrains") or "IDEA_INITIAL_DIRECTORY" in e,
        "vscode_terminal": e.get("TERM_PROGRAM") == "vscode" or "VSCODE_PID" in e,
        "git_bash": bool(e.get("MSYSTEM")),
        "wsl": bool(e.get("WSL_DISTRO_NAME")),
        "ssh": any(k in e for k in ("SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT")),
        "tmux": "TMUX" in e, "screen": "STY" in e,
        "ci": _truthy(e.get("CI")) or _truthy(e.get("GITHUB_ACTIONS")),
        "container": bool(in_container) if in_container is not None else (
            env.is_file("/.dockerenv") or "KUBERNETES_SERVICE_HOST" in e),
        "no_color": "NO_COLOR" in e,
    }
    host = next((name for name, key in (("jetbrains", "jetbrains_terminal"), ("vscode", "vscode_terminal"),
                                        ("windows-terminal", "windows_terminal"), ("git-bash", "git_bash"),
                                        ("wsl", "wsl"), ("tmux", "tmux"), ("screen", "screen"))
                 if flag[key]), None)
    if host is None:
        host = "console" if env.system == "windows" else (e.get("TERM_PROGRAM") or "terminal")
    colour = e.get("COLORTERM", "").lower()
    depth = ("truecolor" if colour in ("truecolor", "24bit") else
             "256" if "256" in e.get("TERM", "") else "basic" if e.get("TERM") or flag["windows_terminal"] else "unknown")
    if term_size is None:
        size = _safe(shutil.get_terminal_size)
        term_size = (size.columns, size.lines) if size else None
    if is_tty is None:
        is_tty = bool(_safe(sys.stdout.isatty))
    shell = None
    if e.get("SHELL"):
        shell = os.path.splitext(os.path.basename(e["SHELL"].replace("\\", "/")))[0]
    elif env.system == "windows":
        shell = "cmd" if "PROMPT" in e and "PSModulePath" not in e else "powershell-or-cmd"
    return {"host": host, "flags": flag, "shell_guess": shell, "colour": depth, "is_tty": is_tty,
            "terminal_columns": term_size[0] if term_size else None,
            "terminal_rows": term_size[1] if term_size else None,
            "values": {k: e[k] for k in SHOW_VALUES if e.get(k) and not k.startswith(("LANG", "LC_"))},
            "markers_present": sorted(k for k in MARKERS if k in e)}
