# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Browsers and WebDriver binaries (Selenium). A browser is NEVER run (it may open a window): its version comes
from the ``<ver>`` folder next to the exe (Windows Edge and Chrome), ``application.ini`` (Firefox) or the app
bundle. A driver only prints its version (``--version``) and exits. The browser/driver major mismatch is a
derived finding (``probes/derived.py``)."""

from __future__ import annotations

from .spec import InfoRule, ToolSpec as T

PF, PF86, LAD, HOME = "{ProgramFiles}", "{ProgramFiles(x86)}", "{LOCALAPPDATA}", "{HOME}"
_FOUR = r"(\d+\.\d+\.\d+\.\d+)"
_VERDIR = "[0-9]*.[0-9]*.[0-9]*.[0-9]*"      # the version folder beside chrome.exe / msedge.exe
_PLIST = InfoRule("../Info.plist", r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>")


def _browser(name, exe, win, lin, mac, info) -> T:
    return T(name, "test", tags=("browser", "selenium"), exe=exe, version=None, home_up=1, win=win, lin=lin, mac=mac,
             info=info)


def _driver(name, sample, exe_glob, *extra_dirs) -> T:
    cache = f"{HOME}/.cache/selenium/{name}/*/*/{name}"
    return T(name, "test", tags=("driver", "selenium"), sample=sample, sample_version=_first_number(sample),
             tools_dirs=(exe_glob, *extra_dirs), win=(cache + ".exe", f"{HOME}/.cache/selenium/{name}/*/*/{name}"),
             lin=(cache,), mac=(cache,), timeout=3.0)


def _first_number(text: str) -> str:
    import re
    return re.search(r"(\d+(?:\.\d+)+)", text).group(1)


BROWSERS = (
    _browser("edge", ("msedge",),
             (f"{PF86}/Microsoft/Edge/Application/msedge.exe", f"{PF}/Microsoft/Edge/Application/msedge.exe"),
             ("/opt/microsoft/msedge/msedge",), ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",),
             (InfoRule(_VERDIR, rf"{_FOUR}", mode="name"),
              InfoRule("../Info.plist", r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>"))),
    _browser("chrome", ("chrome", "google-chrome", "chromium"),
             (f"{PF}/Google/Chrome/Application/chrome.exe", f"{PF86}/Google/Chrome/Application/chrome.exe",
              f"{LAD}/Google/Chrome/Application/chrome.exe"),
             ("/opt/google/chrome/chrome", "/usr/bin/chromium", "/snap/chromium/current/usr/lib/chromium-browser/chrome"),
             ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",),
             (InfoRule(_VERDIR, rf"{_FOUR}", mode="name"), _PLIST)),
    _browser("firefox", ("firefox",),
             (f"{PF}/Mozilla Firefox/firefox.exe", f"{PF86}/Mozilla Firefox/firefox.exe"),
             ("/usr/lib/firefox/firefox", "/opt/firefox/firefox", "/snap/firefox/current/usr/lib/firefox/firefox"),
             ("/Applications/Firefox.app/Contents/MacOS/firefox",),
             (InfoRule("application.ini|../Resources/application.ini", r"^Version=(\S+)"),)),
    _driver("msedgedriver", "Microsoft Edge WebDriver 131.0.2903.51 (abc)", "msedgedriver*", "edgedriver*"),
    _driver("chromedriver", "ChromeDriver 131.0.6778.85 (abc-refs/branch-heads/6778@{#2271})", "chromedriver*"),
    _driver("geckodriver", "geckodriver 0.35.0 ( 2024-09-27)", "geckodriver*"),
)
