# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex.config``: the settings file of an ai-rex install (INI, read with the stdlib ``configparser``).

Where it is read from (first match, nothing else; never from the home folder or the current directory):

1. ``--config PATH`` (a ``.yaml`` / ``.yml`` path is the older YAML config instead, see ``is_legacy``);
2. the environment variable ``AI_REX_CONFIG``;
3. ``<install>/rex.config`` when it exists (the portable install folder, the one holding ``.ai-rex-install``).

Precedence of every setting: command-line flag > environment variable > rex.config > built-in default.

Sections and keys (other names are an error that names the file and the line)::

    [backend]            default = NAME          the backend used without --backend / AI_REX_BACKEND
    [backend.NAME]       provider, base_url, model, api_key_env, timeout, max_tokens,
                         context_window (tokens, for the model of that backend)
    [tools]              shell, shell_path       (the shell for the bash tool and ! commands)
    [permissions]        allow_buffer_size
    [agent]              max_steps, tool_choice, offer_tools  (step budget per request; tool_choice auto |
                         required | none; offer_tools true | false, false = plain chat without tools)

API keys are never stored in the file: ``api_key_env`` holds the NAME of the environment variable that holds the
key. Keys named ``api_key``, ``key``, ``token``, ``secret`` or ``password`` are refused, and no error message ever
repeats a value from the file.
"""

from __future__ import annotations

import configparser
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

FILE_NAME = "rex.config"
EXAMPLE_NAME = "rex.config.example"
ENV_PATH = "AI_REX_CONFIG"
ENV_BACKEND = "AI_REX_BACKEND"

PROVIDERS = ("auto", "openai", "anthropic", "gemini")
SHELLS = ("auto", "bash", "powershell", "cmd")
BACKEND_KEYS = ("provider", "base_url", "model", "api_key_env", "timeout", "max_tokens",
                "context_window")
SECTION_KEYS = {"backend": ("default",), "tools": ("shell", "shell_path"), "permissions": ("allow_buffer_size",),
                "agent": ("max_steps", "tool_choice", "offer_tools"), "ui": ("language", "theme", "hide_unbuilt", "about_extra")}
TOOL_CHOICES = ("auto", "required", "none")  # = ai_runtime_rex.core.agent.policy.TOOL_CHOICES (test pins it)
SECRET_KEYS = ("api_key", "apikey", "key", "token", "secret", "password", "api_token", "access_token")
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
_ENV_NAME = re.compile(r"^[A-Za-z_]\w*$", re.ASCII)
_KEY_PREFIXES = ("sk-", "sk_", "aiza", "xai-", "gsk_", "pk-", "or-")
_SECTION_LINE = re.compile(r"^\[([^\]]*)\]")
_OPTION_LINE = re.compile(r"^([^#;\[\s][^=:]*)[=:]")  # group is stripped by the caller (no lazy+\s* backtracking)


class RexConfigError(ValueError):
    """A rex.config that cannot be used; the message names the file and, when known, the line."""


@dataclass(frozen=True)
class Setting:
    value: Any
    line: int
    path: Path

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}"


@dataclass
class RexConfig:
    path: Path
    default: Optional[Setting] = None
    backends: dict[str, dict[str, Setting]] = field(default_factory=dict)
    tools: dict[str, Setting] = field(default_factory=dict)
    permissions: dict[str, Setting] = field(default_factory=dict)
    agent: dict[str, Setting] = field(default_factory=dict)
    ui: dict[str, Setting] = field(default_factory=dict)  # read by appkit.uiconfig for every front-end

    def backend(self, name: str) -> dict[str, Setting]:
        if name not in self.backends:
            known = ", ".join(sorted(self.backends)) or "none"
            raise RexConfigError(f"{self.path}: no section [backend.{name}] (backends in the file: {known})")
        return self.backends[name]


def is_legacy(path: Path | str) -> bool:
    """True for the older YAML config (``--config config.yaml``), which keeps its own loader."""
    return Path(path).suffix.lower() in (".yaml", ".yml")


def _install_dir() -> Optional[Path]:
    from ai_runtime_rex.core.permissions.allow_buffer import install_dir
    return install_dir()


def locate(flag: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None,
           install: Any = "detect") -> tuple[Optional[Path], str]:
    """(path, origin) of the rex.config to read, or (None, reason). A named file that is missing is an error."""
    env = os.environ if environ is None else environ
    if flag:
        path = Path(flag).expanduser()
        if not path.is_file():
            raise RexConfigError(f"--config {path}: file not found")
        return path, "--config"
    if env.get(ENV_PATH):
        path = Path(env[ENV_PATH]).expanduser()
        if not path.is_file():
            raise RexConfigError(f"{ENV_PATH}={path}: file not found")
        return path, ENV_PATH
    if install == "detect":
        install = _install_dir()
    if install is None:
        return None, "no install folder (running from a checkout)"
    path = Path(install) / FILE_NAME
    if path.is_file():
        return path, "install folder"
    return None, f"no {FILE_NAME} in {install}"


def _lines(text: str) -> dict[tuple[str, str], int]:
    """Line number of each ``[section]`` (key "") and each ``key`` in it, for error messages."""
    out: dict[tuple[str, str], int] = {}
    section = ""
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line[:1].isspace():
            continue
        m = _SECTION_LINE.match(line)
        if m:
            section = m.group(1).strip()
            out.setdefault((section, ""), number)
            continue
        m = _OPTION_LINE.match(line)
        if m:
            out.setdefault((section, m.group(1).strip().lower()), number)
    return out


def _looks_like_key(value: str) -> bool:
    low = value.lower()
    return len(value) > 40 or low.startswith(_KEY_PREFIXES)


def _check_choice(at: str, key: str, value: str, choices: tuple[str, ...]) -> str:
    low = value.strip().lower()
    if low not in choices:
        raise RexConfigError(f"{at}: {key} must be one of {', '.join(choices)}")
    return low


def _check_base_url(at: str, value: str) -> str:
    if not value.startswith(("http://", "https://")):  # NOSONAR S5332 - scheme check of a user-given URL (loopback gateways use http)
        raise RexConfigError(f"{at}: base_url must start with http:// or https://")
    return value


def _check_api_key_env(at: str, value: str) -> str:
    if _looks_like_key(value) or not _ENV_NAME.match(value):
        raise RexConfigError(f"{at}: api_key_env is the NAME of an environment variable (e.g. OPENAI_API_KEY), "
                             f"never the key itself")
    return value


def _check_timeout(at: str, value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        number = 0.0
    if not number > 0:  # NOSONAR S1940 - "not >" also rejects NaN, "<=" would not
        raise RexConfigError(f"{at}: timeout must be a number of seconds above 0")
    return number


def _check_count(at: str, value: str, message: str) -> int:
    if not value.isdigit() or int(value) <= 0:
        raise RexConfigError(f"{at}: {message}")
    return int(value)


def _check_bool(at: str, key: str, value: str) -> bool:
    low = value.strip().lower()
    if low not in _BOOL_WORDS:
        raise RexConfigError(f"{at}: {key} must be true or false")
    return _BOOL_WORDS[low]


def _check_buffer_size(at: str, value: str) -> int:
    from ai_runtime_rex.core.permissions.allow_buffer import parse_size
    try:
        return parse_size(value)
    except ValueError as exc:
        raise RexConfigError(f"{at}: allow_buffer_size: {exc}") from None


def _check_default(at: str, value: str) -> str:
    if not _NAME.match(value):
        raise RexConfigError(f"{at}: default must be a backend name (letters, digits, - _)")
    return value


_BOOL_WORDS = {"1": True, "true": True, "yes": True, "on": True, "0": False, "false": False, "no": False,
               "off": False}
_CHECKS: dict[str, Any] = {  # key -> check(at, value); keys not listed (model, shell_path) are free text
    "provider": lambda at, v: _check_choice(at, "provider", v, PROVIDERS),
    "base_url": _check_base_url,
    "api_key_env": _check_api_key_env,
    "timeout": _check_timeout,
    "max_tokens": lambda at, v: _check_count(at, v, "max_tokens must be a whole number above 0"),
    "context_window": lambda at, v: _check_count(
        at, v, "context_window must be a whole number of tokens above 0 (e.g. 131072)"),
    "shell": lambda at, v: _check_choice(at, "shell", v, SHELLS),
    "allow_buffer_size": _check_buffer_size,
    "max_steps": lambda at, v: _check_count(at, v, "max_steps must be a whole number above 0"),
    "tool_choice": lambda at, v: _check_choice(at, "tool_choice", v, TOOL_CHOICES),
    "offer_tools": lambda at, v: _check_bool(at, "offer_tools", v), "hide_unbuilt": lambda at, v: _check_bool(at, "hide_unbuilt", v),
    "default": _check_default,
}


def _check(path: Path, section: str, key: str, value: str, line: int) -> Any:  # NOSONAR S1172 - section kept for the uniform call shape
    """The checked (and converted) value of one entry; RexConfigError naming file and line otherwise."""
    check = _CHECKS.get(key)
    return check(f"{path}, line {line}", value) if check is not None else value


def _read_ini(text: str, path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=True, default_section="\0no-default",
                                       inline_comment_prefixes=("#", ";"), empty_lines_in_values=False)
    try:
        parser.read_string(text, source=str(path))
    except configparser.MissingSectionHeaderError as exc:
        raise RexConfigError(f"{path}, line {exc.lineno}: settings must come after a [section] header") from None
    except configparser.DuplicateSectionError as exc:
        raise RexConfigError(f"{path}, line {exc.lineno}: section [{exc.section}] appears twice") from None
    except configparser.DuplicateOptionError as exc:
        raise RexConfigError(f"{path}, line {exc.lineno}: {exc.option} appears twice in [{exc.section}]") from None
    except configparser.ParsingError as exc:
        number = exc.errors[0][0] if exc.errors else "?"
        raise RexConfigError(f"{path}, line {number}: not a 'key = value' line, a [section] header or a comment") \
            from None
    except configparser.Error as exc:  # pragma: no cover - other parser errors carry no value either
        raise RexConfigError(f"{path}: {type(exc).__name__}") from None
    return parser


def _section_target(rc: RexConfig, name: str, at: str) -> tuple[tuple[str, ...], dict]:
    """(allowed keys, dict the settings go to) for section ``name``; ``at`` = 'PATH, line N' of its header."""
    if name.startswith("backend."):
        backend = name[len("backend."):]
        if not _NAME.match(backend):
            raise RexConfigError(f"{at}: backend name {backend!r} may hold only letters, digits, - and _")
        return BACKEND_KEYS, rc.backends.setdefault(backend, {})
    if name in SECTION_KEYS:
        return SECTION_KEYS[name], {"backend": {}, "tools": rc.tools, "permissions": rc.permissions,
                                    "agent": rc.agent, "ui": rc.ui}[name]
    raise RexConfigError(f"{at}: unknown section [{name}] (use [backend], "
                         f"[backend.NAME], [tools], [permissions], [agent] or [ui])")


def _read_section(rc: RexConfig, parser: configparser.ConfigParser, section: str, lines: dict) -> None:
    path = rc.path
    name = section.strip()
    sline = lines.get((name, ""), 0)
    allowed, target = _section_target(rc, name, f"{path}, line {sline}")
    for key, raw in parser.items(section):
        line = lines.get((name, key), sline)
        if key in SECRET_KEYS:
            raise RexConfigError(f"{path}, line {line}: API keys are never stored in {FILE_NAME}; put the key "
                                 f"in an environment variable and name it with api_key_env = NAME")
        if key not in allowed:
            raise RexConfigError(f"{path}, line {line}: unknown key {key!r} in [{name}] "
                                 f"(allowed: {', '.join(allowed)})")
        value = (raw or "").strip()
        if value == "":
            continue  # "key =" means not set
        setting = Setting(_check(path, name, key, value, line), line, path)
        if name == "backend":
            rc.default = setting
        else:
            target[key] = setting


def parse(text: str, path: Path | str) -> RexConfig:
    path = Path(path)
    lines = _lines(text)
    parser = _read_ini(text, path)
    rc = RexConfig(path=path)
    for section in parser.sections():
        _read_section(rc, parser, section, lines)
    if rc.default is not None and rc.default.value not in rc.backends:
        known = ", ".join(sorted(rc.backends)) or "none"
        raise RexConfigError(f"{path}, line {rc.default.line}: default = {rc.default.value} names no "
                             f"[backend.{rc.default.value}] section (backends in the file: {known})")
    return rc




def load(path: Path | str) -> RexConfig:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise RexConfigError(f"{path}: not UTF-8 text") from None
    except OSError as exc:
        raise RexConfigError(f"{path}: cannot read ({exc.strerror or exc})") from None
    return parse(text, path)


@dataclass
class Selection:
    """The rex.config in use (or None), where it came from, and the chosen backend."""
    config: Optional[RexConfig] = None
    origin: str = ""
    backend: Optional[str] = None
    backend_origin: str = ""

    def section(self) -> dict[str, Setting]:
        if self.config is None or self.backend is None:
            return {}
        return self.config.backend(self.backend)

    def endpoint(self) -> dict[str, tuple[Any, str]]:
        """The chosen backend's values as {key: (value, "file PATH:LINE")} for ``envconfig.resolve_endpoint``."""
        return {k: (s.value, f"file {s.where}") for k, s in self.section().items()}

    def tool(self, key: str) -> Optional[Setting]:
        return self.config.tools.get(key) if self.config else None

    def permission(self, key: str) -> Optional[Setting]:
        return self.config.permissions.get(key) if self.config else None

    def agent(self, key: str) -> Optional[Setting]:
        return self.config.agent.get(key) if self.config else None


def select(flag_path: Optional[Path | str] = None, backend: Optional[str] = None,
           environ: Optional[Mapping[str, str]] = None, install: Any = "detect") -> Selection:
    """Find and read rex.config and choose the backend: ``--backend`` > ``AI_REX_BACKEND`` > ``[backend] default``.

    Raises RexConfigError for a bad file, an unknown backend, or a backend asked for without any rex.config.
    """
    env = os.environ if environ is None else environ
    path, origin = locate(flag_path, env, install)
    rc = load(path) if path is not None else None
    sel = Selection(rc, origin)
    name, how = (backend, "--backend") if backend else (env.get(ENV_BACKEND) or None, f"env {ENV_BACKEND}")
    if name:
        if rc is None:
            raise RexConfigError(f"{how} {name}: no {FILE_NAME} found ({origin})")
        rc.backend(name)  # raises for an unknown name
        sel.backend, sel.backend_origin = name, how
    elif rc is not None and rc.default is not None:
        sel.backend, sel.backend_origin = rc.default.value, f"file {rc.default.where}"
    return sel
