# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The race configuration file (TOML): one [race] table and optional [[pair]] tables."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

RUNTIMES = ("rex", "claude", "goose")
ENGINES = ("auto", "docker", "podman")
DEFAULT_IMAGE = "race-devbox:1"


class ConfigError(ValueError):
    """The config file is missing something or has a wrong value."""


@dataclass(frozen=True)
class Pair:
    name: str
    architect: str
    executor: str


@dataclass
class Config:
    task: Path
    pairs: list[Pair]
    runtimes: list[str]
    kiko_url: str = "http://127.0.0.1:4000"
    time_cap_min: float = 180
    max_rejects: int = 2
    engine: str = "auto"
    image: str = DEFAULT_IMAGE
    runs_dir: Path = Path("runs")
    proxy_bind: str = ""
    proxy_host: str = ""
    call_cap_min: float = 60
    final_cap_min: float = 30
    base_dir: Path = field(default_factory=Path.cwd)


def _text(table: dict, key: str, default: str = "") -> str:
    value = table.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"[race] {key} must be a string")
    return value.strip()


def _number(table: dict, key: str, default: float, allow_zero: bool = False) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"[race] {key} must be a number")
    if value < 0 or (value == 0 and not allow_zero):
        raise ConfigError(f"[race] {key} must be above {'or equal to ' if allow_zero else ''}0")
    return value


def _pairs(race: dict, extra: list) -> list[Pair]:
    pairs: list[Pair] = []
    if race.get("architect") or race.get("executor"):
        pairs.append(Pair("main", _text(race, "architect"), _text(race, "executor")))
    for i, row in enumerate(extra, 1):
        if not isinstance(row, dict):
            raise ConfigError("[[pair]] must be a table")
        pairs.append(Pair(_text(row, "name", f"p{i}"), _text(row, "architect"), _text(row, "executor")))
    if not pairs:
        raise ConfigError("no model pair: set architect and executor in [race] or add [[pair]] tables")
    names = [p.name for p in pairs]
    for pair in pairs:
        if not pair.architect or not pair.executor:
            raise ConfigError(f"pair {pair.name}: architect and executor are both required")
        if not pair.name.replace("-", "").replace("_", "").isalnum():
            raise ConfigError(f"pair name {pair.name!r}: use letters, digits, - and _")
    if len(set(names)) != len(names):
        raise ConfigError(f"pair names must be unique: {names}")
    return pairs


def _runtimes(race: dict) -> list[str]:
    runtimes = race.get("runtimes", list(RUNTIMES))
    if not isinstance(runtimes, list) or not runtimes:
        raise ConfigError("[race] runtimes must be a non-empty list")
    bad = [r for r in runtimes if r not in RUNTIMES]
    if bad:
        raise ConfigError(f"unknown runtime {bad}; known: {list(RUNTIMES)}")
    return list(dict.fromkeys(runtimes))


def parse(data: dict, base_dir: Path) -> Config:
    """Build a Config from parsed TOML; relative paths are relative to `base_dir` (the config file's folder)."""
    race = data.get("race")
    if not isinstance(race, dict):
        raise ConfigError("missing [race] table")
    task = _text(race, "task")
    if not task:
        raise ConfigError("[race] task is required")
    engine = _text(race, "engine", "auto")
    if engine not in ENGINES:
        raise ConfigError(f"[race] engine must be one of {list(ENGINES)}")
    kiko_url = _text(race, "kiko_url", "http://127.0.0.1:4000").rstrip("/")
    if not kiko_url.startswith(("http://", "https://")):
        raise ConfigError("[race] kiko_url must start with http:// or https://")
    return Config(
        task=(base_dir / task), pairs=_pairs(race, data.get("pair", [])), runtimes=_runtimes(race),
        kiko_url=kiko_url, time_cap_min=_number(race, "time_cap_min", 180),
        max_rejects=int(_number(race, "max_rejects", 2, allow_zero=True)), engine=engine,
        image=_text(race, "image", DEFAULT_IMAGE), runs_dir=base_dir / _text(race, "runs_dir", "runs"),
        proxy_bind=_text(race, "proxy_bind"), proxy_host=_text(race, "proxy_host"),
        call_cap_min=_number(race, "call_cap_min", 60), final_cap_min=_number(race, "final_cap_min", 30),
        base_dir=base_dir)


def load(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    return parse(data, path.resolve().parent)
