# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Find every install of a tool: env homes, PATH, registry, well-known folders. Lookups only."""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
from dataclasses import dataclass, field

from ..catalog.spec import ToolSpec
from .env import Env

MAX_INSTALLS = 16
SOURCE_ORDER = ("tools-folder", "env", "path", "registry", "dir")
TOOLS_FOLDER = "tools"


@dataclass
class Cand:
    path: str
    source: str
    flags: list[str] = field(default_factory=list)
    label: str | None = None


def norm(path: str) -> str:
    return path.replace("\\", "/")


def _variants(path: str, system: str) -> list[str]:
    """The path as given and, on Windows, with an executable suffix."""
    base = norm(path)
    if system != "windows" or os.path.splitext(base)[1]:
        return [base]
    return [base, base + ".exe", base + ".cmd", base + ".bat"]


def _existing(env: Env, path: str) -> str | None:
    for variant in _variants(path, env.system):
        if env.is_file(variant):
            return variant
    return None


class _Collector:
    def __init__(self, spec: ToolSpec, env: Env) -> None:
        self.spec, self.env = spec, env
        self.found: dict[str, Cand] = {}
        self.skips = [re.compile(p) for p in spec.skip]

    def key(self, path: str) -> str:
        real = os.path.realpath(path)
        return real.lower() if self.env.system == "windows" else real

    def add(self, path: str, source: str, flag: str | None = None,
            label: str | None = None) -> Cand | None:
        path = norm(path)
        if any(p.search(path.lower()) for p in self.skips):
            return None
        known = self.found.get(self.key(path))
        if known is None:
            if len(self.found) >= MAX_INSTALLS:
                return None
            known = self.found[self.key(path)] = Cand(path, source, [], label)
        if flag and flag not in known.flags:
            known.flags.append(flag)
        if label and not known.label:
            known.label = label
        return known


def find_candidates(spec: ToolSpec, env: Env) -> list[Cand]:
    """All installs of ``spec`` on this machine, deduplicated by resolved path (CR-1)."""
    out = _Collector(spec, env)
    _from_tools_folder(spec, env, out)      # the owner's portable folder always comes first
    for var, rel in spec.env_homes:
        home = env.environ.get(var)
        hit = _existing(env, f"{home}/{rel}") if home else None
        if hit:
            out.add(hit, "env", f"env:{var}")
    first = True
    for name in spec.names:
        for hit in env.which_all(name) or []:
            cand = out.add(hit, "path", "PATH")
            if first and cand is not None:
                out.add(hit, "path", "default")
                first = False
    if env.system == "windows":
        _from_registry(spec, env, out)
    for pattern in spec.patterns(env.system):
        expanded = env.expand(pattern)
        for hit in (env.glob(expanded) if expanded else []):
            out.add(hit, "dir")
    return list(out.found.values())


def _from_registry(spec: ToolSpec, env: Env, out: _Collector) -> None:
    for rule in spec.registry:
        for values in env.registry(rule.key):
            base = values.get(rule.value)
            if not base:
                continue
            if rule.rel is None:
                hit = norm(base) if env.is_dir(norm(base)) else None
            else:
                hit = _existing(env, base if not rule.rel else f"{base}/{rule.rel}")
            if hit:
                out.add(hit, "registry", None, values.get(rule.label) if rule.label else None)


def _from_tools_folder(spec: ToolSpec, env: Env, out: _Collector) -> None:
    """Generic rule: a sub-folder of ``~/tools`` whose name matches the row's folder patterns
    (default ``<name>*`` for every exe name, plus ``spec.tools_dirs``) holds the tool in ``<dir>/bin/<exe>``
    or ``<dir>/<exe>``. Loose files in ``~/tools`` (``mvn.cmd`` shims) are not installs."""
    if not env.home:
        return
    root = f"{norm(env.home).rstrip('/')}/{TOOLS_FOLDER}"
    patterns = [p.lower() for p in (*spec.tools_dirs, *(f"{n}*" for n in spec.names))]
    for folder in env.glob(f"{_glob_escape(root)}/*"):
        if not env.is_dir(folder) or not any(
                fnmatch.fnmatchcase(posixpath.basename(norm(folder)).lower(), p) for p in patterns):
            continue
        word = {"windows": "windows", "linux": "linux", "darwin": "macosx"}.get(env.system, "")
        for rel_path in spec.tools_rel:      # a portable server folder ships launchers for every OS: take ours
            hit = _existing(env, f"{norm(folder)}/{rel_path}") if word in rel_path or not word else None
            if hit:
                out.add(hit, "tools-folder")
        for rel in ("bin/", ""):
            for name in spec.names:
                hit = _existing(env, f"{norm(folder)}/{rel}{name}")
                if hit:
                    out.add(hit, "tools-folder")


def _glob_escape(path: str) -> str:
    from glob import escape
    return escape(path)
