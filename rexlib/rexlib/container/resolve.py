# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``detect_container``: code arguments > a container config file > ``REX_CONTAINER`` > detection, per field.

The config file (TOML) and ``REX_CONTAINER`` (``key=value;key=value``) are strict: unknown keys, bad values,
duplicates and empty entries refuse the WHOLE source; ``detect_container`` then ignores it and records an
``Evidence("refused", reason, source)`` instead of raising. Arguments in code are checked and raise
``ContainerError`` (a programming error). HINTS only: never use the result for a security decision.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from . import detect
from .model import (DETECTED, SOURCE_CODE, SOURCE_CONFIG, SOURCE_ENV, UNKNOWN, Container,
                    ContainerError, Evidence, OsInfo, check_value, shown)
from .probe import MAX_FILE_BYTES, Probe, read_regular

ENV_VAR = "REX_CONTAINER"
MAX_ENV_CHARS = 1024
T = TypeVar("T")


def parse_env(text: str) -> dict[str, Any]:
    """Parse ``REX_CONTAINER`` (``channel=gui;host_app=vscode;interactive=false``). Strict: every entry is
    ``key=value`` with a key of ``DECLARABLE`` and an allowed value, no duplicates; raises ``ContainerError``."""
    if len(text) > MAX_ENV_CHARS:
        raise ContainerError(f"{ENV_VAR} is longer than {MAX_ENV_CHARS} characters")
    found: dict[str, Any] = {}
    for number, entry in enumerate(text.split(";"), start=1):
        key, sep, raw = (part.strip() for part in entry.partition("="))
        if not sep or not key:
            raise ContainerError(f"{ENV_VAR} entry {number} is not key=value")
        value: Any = raw
        if key == "interactive":
            value = {"true": True, "false": False}.get(raw, raw)
        check_value(key, value, f"{ENV_VAR} entry {number}")  # first: only a known key may be named below
        if key in found:
            raise ContainerError(f"{ENV_VAR} names {shown(key)} twice")
        found[key] = value
    return found


def load_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read a container config file (TOML: top-level ``channel``, ``host_app``, ``mode`` strings and an
    ``interactive`` boolean). Strict; raises ``ContainerError`` and nothing else (deep nesting that makes the TOML
    parser recurse too far, a FIFO, anything) for a missing, large, broken or wrong file."""
    try:
        return _load_config(path)
    except ContainerError:
        raise
    except Exception as exc:  # RecursionError, MemoryError, ...: still a refused file, never a crash
        raise ContainerError(f"the container config cannot be read ({type(exc).__name__})") from None


def _load_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    data = read_regular(path, MAX_FILE_BYTES + 1)
    if data is None:
        raise ContainerError("cannot read the container config (missing, unreadable or not a regular file)")
    if len(data) > MAX_FILE_BYTES:
        raise ContainerError(f"the container config is larger than {MAX_FILE_BYTES} bytes")
    try:
        table = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ContainerError(f"the container config is not valid TOML: {exc}") from None
    for number, (key, value) in enumerate(table.items(), start=1):
        check_value(key, value, f"config key {number}")
    return dict(table)


def _layers(declared: dict[str, Any], config: str | os.PathLike[str] | None,
            probe: Probe) -> tuple[list[tuple[str, Mapping[str, Any]]], list[Evidence]]:
    """``[(source, values)]`` from highest to lowest precedence, and the refused sources."""
    layers: list[tuple[str, Mapping[str, Any]]] = [(SOURCE_CODE, declared)]
    refused: list[Evidence] = []
    if config is not None and os.path.isfile(config):
        try:
            layers.append((SOURCE_CONFIG, load_config(config)))
        except ContainerError as exc:
            refused.append(Evidence("refused", str(exc), SOURCE_CONFIG))
        except Exception as exc:  # the boundary: a source never takes detection down
            refused.append(Evidence("refused", f"failed ({type(exc).__name__})", SOURCE_CONFIG))
    text = _safe(lambda: str(probe.env.get(ENV_VAR) or ""), lambda _: "")
    if text.strip():
        try:
            layers.append((SOURCE_ENV, parse_env(text)))
        except ContainerError as exc:
            refused.append(Evidence("refused", str(exc), SOURCE_ENV))
        except Exception as exc:  # the boundary: a source never takes detection down
            refused.append(Evidence("refused", f"failed ({type(exc).__name__})", SOURCE_ENV))
    return layers, refused


def _safe(rule: Callable[[], T], fallback: Callable[[str], T]) -> T:
    """Run a detection rule; on any error ``fallback(source)`` with the error type in the source."""
    try:
        return rule()
    except Exception as exc:  # detection never raises
        return fallback(f"{DETECTED}failed ({type(exc).__name__})")


def _pick(field: str, layers: list[tuple[str, Mapping[str, Any]]], detected: Callable[[], tuple[Any, str]],
          evidence: list[Evidence]) -> Any:
    """The value of ``field`` from the first layer that has it, else from ``detected()``; records the source."""
    for source, values in layers:
        if field in values:
            value = values[field]
            evidence.append(Evidence(field, _text(value), source))
            return value
    value, source = detected()
    evidence.append(Evidence(field, _text(value), source))
    return value


def _text(value: object) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def detect_container(*, channel: str | None = None, mode: str | None = None, host_app: str | None = None,
                     interactive: bool | None = None, config: str | os.PathLike[str] | None = None,
                     probe: Probe | None = None) -> Container:
    """Where this runtime lives. Arguments given here win, then the TOML file ``config`` (the app passes the path
    of its ``container.toml``; a missing file is skipped), then ``REX_CONTAINER``, then detection. ``embedded`` is
    never detected: the host app declares it. Never raises for what it reads (a broken source is refused and
    recorded); bad arguments raise ``ContainerError``. HINTS only: never use them for a security decision."""
    declared = {k: v for k, v in (("channel", channel), ("mode", mode), ("host_app", host_app),
                                  ("interactive", interactive)) if v is not None}
    for key, value in declared.items():
        check_value(key, value)
    probe = probe if probe is not None else _safe(Probe.real, lambda _: Probe())
    layers, refused = _layers(declared, config, probe)
    info, evidence = _safe(lambda: detect.os_info(probe),
                           lambda source: (OsInfo(), [Evidence("os.system", UNKNOWN, source)]))
    tty = _pick("interactive", layers, lambda: _safe(lambda: detect.interactive(probe),
                                                    lambda source: (False, source)), evidence)
    found_app = _pick("host_app", layers, lambda: _safe(lambda: detect.host_app(probe, tty),
                                                       lambda source: (UNKNOWN, source)), evidence)
    seen_mode, mode_source, hint_list = _safe(lambda: detect.mode(probe), lambda source: ("native", source, []))
    found_mode = _pick("mode", layers, lambda: (seen_mode, mode_source), evidence)
    found_channel = _pick("channel", layers, lambda: ("cli", DETECTED + "default (no channel declared)"), evidence)
    hints = tuple(sorted({hint for hint, _ in hint_list}))
    evidence += [Evidence("hint", hint, source) for hint, source in hint_list]
    return Container(os=info, host_app=found_app, mode=found_mode, hints=hints, channel=found_channel,
                     interactive=tty, evidence=tuple(evidence + refused))

