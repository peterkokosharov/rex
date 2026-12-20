# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Web-only settings of ``rex web`` (design D5): built-in defaults, then ``rex-web.config``, then ``REX_WEB_*``
environment variables, then the command line.

The engine settings (endpoint, model, key, tools) are NOT resolved here: the rex child resolves them itself (flag >
``AI_REX_<SECTION>__<KEY>`` env > its config file > default; ``--jsonl`` does not read rex.config, see rexproc). ``endpoint`` and
``model`` here are only what the page starts with when set; empty means "the child's own default".

``rex-web.config`` (INI, section ``[web]``) is looked up in this order: the ``--config`` argument, the
``REX_WEB_CONFIG`` environment variable, ``rex-web.config`` in the rex install folder. The current directory is
never searched. ``rex.config`` is never written.
"""
import configparser
import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Mapping, Optional

from ai_runtime_rex.cli.paths import install_dir

LANGUAGES = ("en", "bg", "de", "fr", "ru", "zh")
SECTION = "web"
FILE_NAME = "rex-web.config"
ROOT = install_dir()

# key -> environment variable
ENV = {
    "endpoint": "REX_WEB_ENDPOINT",
    "model": "REX_WEB_MODEL",
    "workspace": "REX_WEB_WORKSPACE",
    "python": "REX_WEB_PYTHON",
    "port": "REX_WEB_PORT",
    "language": "REX_WEB_LANG",
    "local_tools": "REX_WEB_LOCAL_TOOLS",
}


class ConfigError(Exception):
    """Message is safe to show to the user."""


@dataclass
class Config:
    endpoint: str = ""         # empty: the child's own endpoint (rex.config / AI_REX_BASE_URL / default)
    model: str = ""            # empty: the child's own model
    workspace: str = ""
    python: str = ""           # empty: the Python that runs rex web
    port: int = 4100
    language: str = ""         # empty: the browser's language
    local_tools: bool = False  # --local-tools for the child: tools on the host without the guard (R4: opt-in)
    skip_permissions: bool = False  # [web] skip_permissions: the child gets --dangerously-skip-permissions (needs
    #                                 local_tools; set in rex-web.config only: no flag, no env, never the CLI's)
    source: str = ""           # the rex-web.config that was read, or ""


def normalize_lang(value: Any) -> str:
    """'bg_BG.UTF-8' -> 'bg', 'de-AT' -> 'de'; '' for anything that is not one of LANGUAGES."""
    if not isinstance(value, str):
        return ""
    code = value.strip().replace("-", "_").split("_")[0].split(".")[0].lower()
    return code if code in LANGUAGES else ""


def _bool(value: Any, key: str) -> bool:
    v = str(value).strip().lower()
    if v in ("1", "yes", "true", "on"):
        return True
    if v in ("0", "no", "false", "off"):
        return False
    raise ConfigError("%s: expected yes or no, got %r" % (key, value))


def _port(value: Any, key: str = "port") -> int:
    try:
        port = int(str(value).strip())
    except ValueError:
        raise ConfigError("%s: not a number: %r" % (key, value)) from None
    if not 0 <= port <= 65535:
        raise ConfigError("%s: out of range: %d" % (key, port))
    return port


def _set(cfg: "Config", key: str, value: Any) -> None:
    if key == "port":
        cfg.port = _port(value)
    elif key in ("local_tools", "skip_permissions"):
        setattr(cfg, key, _bool(value, key))
    elif key == "language":
        cfg.language = normalize_lang(value)
    else:
        setattr(cfg, key, str(value).strip())


def find_file(arg: Optional[str] = None, environ: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Path of the rex-web.config to read, or None. An explicitly named file must exist."""
    environ = os.environ if environ is None else environ
    for given in (arg, environ.get("REX_WEB_CONFIG")):
        if given:
            p = Path(given).expanduser()
            if not p.is_absolute():
                raise ConfigError("config file must be an absolute path: %s" % given)
            if not p.is_file():
                raise ConfigError("config file not found: %s" % p)
            return p
    p = ROOT / FILE_NAME
    return p if p.is_file() else None


def _read_file(cfg: "Config", path: Path) -> None:
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
    try:
        with open(path, encoding="utf-8-sig") as f:
            parser.read_file(f)
    except (OSError, configparser.Error) as exc:
        raise ConfigError("cannot read %s: %s" % (path, exc)) from None
    if parser.has_section(SECTION):
        known = {f.name for f in fields(Config)} - {"source"}
        for key, value in parser.items(SECTION):
            if key in known:
                _set(cfg, key, value)
    cfg.source = str(path)


def load(file: Optional[str] = None, environ: Optional[Mapping[str, str]] = None,
         overrides: Optional[Mapping[str, Any]] = None) -> "Config":
    """Build the Config. ``file``: path or None (see find_file); ``overrides``: dict from the command line."""
    environ = os.environ if environ is None else environ
    cfg = Config()
    path = find_file(file, environ)
    if path is not None:
        _read_file(cfg, path)
    for key, var in ENV.items():
        value = environ.get(var)
        if value is not None and value != "":
            _set(cfg, key, value)
    for key, value in (overrides or {}).items():
        if value is not None:
            _set(cfg, key, value)
    if cfg.skip_permissions and not cfg.local_tools:
        raise ConfigError("skip_permissions needs local_tools (in guard mode the container is the boundary)")
    return cfg
