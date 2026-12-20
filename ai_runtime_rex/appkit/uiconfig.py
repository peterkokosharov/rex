# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The ONE reader of rex.config for every front-end (``rex cli``, later ``rex ui`` and ``rex web``): the chosen
backend, its model and base URL (the existing ``[backend]`` keys, not duplicated) and the ``[ui]`` section.

``[ui]`` keys (all optional): ``language`` (default: the detected user language, else ``en``), ``theme`` (``classic``
= the current toolkit colours), ``hide_unbuilt`` (``yes``: leave the "not implemented yet" menu items out; default
``no``) and ``about_extra`` (one line added to the About box). No second config file. stdlib only; nothing is written.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path
from typing import Mapping, Optional

from .where import install_dir

DEFAULT_BASE_URL = "http://127.0.0.1:4000"
DEFAULT_MODEL = "sonnet"
DEFAULT_THEME = "classic"
UI_KEYS = ("language", "theme", "hide_unbuilt", "about_extra")
_TRUE = ("1", "yes", "true", "on")


def config_files(environ: Optional[Mapping[str, str]] = None) -> list[str]:
    """Candidate rex.config files in the order ai-rex looks: ``AI_REX_CONFIG``, the install folder, ``~/.config/ai-rex``."""
    env = os.environ if environ is None else environ
    install = install_dir()
    return [c for c in (env.get("AI_REX_CONFIG"), str(install / "rex.config") if install else None,
                        str(Path.home() / ".config" / "ai-rex" / "rex.config")) if c]


def load(environ: Optional[Mapping[str, str]] = None) -> tuple[configparser.ConfigParser, Optional[str]]:
    """(parser, path of the file read or None). A broken file reads as empty."""
    for name in config_files(environ):
        parser = configparser.ConfigParser(interpolation=None)
        try:
            if parser.read(name, encoding="utf-8"):
                return parser, name
        except (configparser.Error, OSError):
            continue
    return configparser.ConfigParser(interpolation=None), None


def config_summary(environ: Optional[Mapping[str, str]] = None) -> dict:
    """Backend, model and base URL without a subprocess: environment > rex.config > default."""
    env = os.environ if environ is None else environ
    parser, _ = load(environ)
    chosen = parser.get("backend", "default", fallback=None)
    section = f"backend.{chosen}"
    has = bool(chosen) and parser.has_section(section)
    return {"backend": chosen if has else "kiko",
            "model": env.get("AI_REX_MODEL") or (parser.get(section, "model", fallback=None) if has else None)
            or DEFAULT_MODEL,
            "base_url": env.get("AI_REX_BASE_URL") or (parser.get(section, "base_url", fallback=None) if has else None)
            or DEFAULT_BASE_URL}


def ui_settings(environ: Optional[Mapping[str, str]] = None, detected_language: Optional[str] = None) -> dict:
    """The values every front-end shows: ``[ui]`` keys with their defaults plus the backend and model."""
    parser, path = load(environ)
    get = lambda key: parser.get("ui", key, fallback="").strip()  # noqa: E731
    summary = config_summary(environ)
    return {"language": get("language") or detected_language or "en", "theme": get("theme") or DEFAULT_THEME,
            "hide_unbuilt": get("hide_unbuilt").lower() in _TRUE, "about_extra": get("about_extra"),
            "backend": summary["backend"], "model": summary["model"], "config_file": path}
