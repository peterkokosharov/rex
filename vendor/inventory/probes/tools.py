# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Probe the catalog: find installs, read versions from files first, run version commands last
(in parallel, short timeouts), never raise. ``quick`` = lookups and small files only."""

from __future__ import annotations

import posixpath
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Iterable

from ..catalog.owners import is_shim, owner_of
from ..catalog.spec import InfoRule, ToolSpec
from .env import Env
from .find import Cand, find_candidates
from .runner import forbidden

DEADLINE_S = 12.0
WORKERS = 8
RAW_MAX = 120
#: macOS /usr/bin stubs that open an installer dialog when the developer tools are missing.
CLT_SHIMS = frozenset({"git", "python3", "java", "clang", "clang++", "gcc", "g++", "make", "cc", "svn"})


def _home(path: str, up: int) -> str:
    parts = posixpath.dirname(path)
    for _ in range(up - 1):
        parts = posixpath.dirname(parts)
    return parts


def _first(regex: str, text: str) -> str | None:
    match = re.search(regex, text, re.MULTILINE)
    if not match:
        return None
    groups = [g for g in match.groups() if g]
    return (groups[0] if groups else match.group(0)).strip()


def _info(rule: InfoRule, home: str, env: Env) -> str | None:
    for rel in rule.rel.split("|"):
        if rule.mode == "name":
            from glob import escape
            hits = env.glob(f"{escape(home)}/{rel}")
            found = _first(rule.regex, posixpath.basename(hits[0])) if hits else None
        else:
            text = env.read_text(f"{home}/{rel}")
            found = _first(rule.regex, text) if text else None
        if found:
            return found
    return None


def static_facts(spec: ToolSpec, cand: Cand, env: Env) -> dict:
    """Version, vendor, kind and flags from files and names only (cost c1/c2)."""
    home = _home(cand.path, spec.home_up)
    facts: dict = {"home": home, "version": None, "vendor": None, "cost": "c1"}
    for rule in spec.info:
        value = _info(rule, home, env)
        if value and not facts.get(rule.field):
            facts[rule.field] = value
            if rule.field == "version":
                facts["cost"] = "c2"
    if not facts["version"] and spec.path_regex:
        facts["version"] = _first(spec.path_regex, cand.path)
    sibling_dir = posixpath.dirname(cand.path)
    suffix = posixpath.splitext(cand.path)[1]
    flags = []
    for sibling in spec.siblings + tuple(s for s, _ in spec.kinds):
        if env.is_file(f"{sibling_dir}/{sibling}{suffix}"):
            flags.append(f"has-{sibling}")
    facts["kind"] = next((k for s, k in spec.kinds if f"has-{s}" in flags), spec.default_kind)
    facts["flags"] = sorted(set(flags))
    return facts


def _run_version(spec: ToolSpec, cand: Cand, env: Env) -> dict:
    """Run the version command; never raises. Returns version / raw / error."""
    argv = [cand.path, *(spec.version or ())]
    if env.system == "darwin" and cand.path.startswith("/usr/bin/") and posixpath.basename(cand.path) in CLT_SHIMS:
        return {"error": "clt-shim-not-run"}
    reason = forbidden(argv)
    if reason:
        return {"error": "refused", "raw": reason}
    try:
        result = env.runner(argv, spec.timeout)
    except (subprocess.TimeoutExpired, TimeoutError):
        return {"error": "timeout"}
    except PermissionError:
        return {"error": "refused"}
    except Exception as exc:  # noqa: BLE001 - a probe never raises
        return {"error": f"run-failed: {type(exc).__name__}"}
    text = {"stdout": result.stdout, "stderr": result.stderr}.get(spec.stream,
                                                                  result.stdout + "\n" + result.stderr)
    raw = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:RAW_MAX]
    return {"version": _first(spec.regex, text), "raw": raw}


def _row(spec: ToolSpec, cand: Cand | None) -> dict:
    row = {"name": spec.name, "category": spec.category, "tier": spec.tier, "tags": list(spec.tags),
           "found": cand is not None, "path": None, "home": None, "version": None, "version_raw": None,
           "vendor": None, "version_cmd": None, "kind": None, "source": None, "flags": [],
           "owner": None, "cost": None, "error": None}
    if cand is None:
        return row
    row.update(path=cand.path, source=cand.source, flags=list(cand.flags), kind=cand.label)
    if is_shim(cand.path):
        row["flags"].append("shim")
    row["owner"] = owner_of(cand.path)
    return row


def probe_tool(spec: ToolSpec, env: Env) -> list[dict]:
    """Rows for one spec without running anything: one per install, or one 'not found' row."""
    try:
        cands = find_candidates(spec, env)
    except Exception:  # noqa: BLE001
        return [{**_row(spec, None), "error": "lookup-failed"}]
    if not cands:
        return [_row(spec, None)]
    rows = []
    for cand in cands:
        row = _row(spec, cand)
        try:
            facts = static_facts(spec, cand, env)
        except Exception:  # noqa: BLE001
            facts = {}
        row["home"] = facts.get("home")
        row["version"], row["vendor"] = facts.get("version"), facts.get("vendor")
        row["cost"] = facts.get("cost")
        row["kind"] = facts.get("kind") or row["kind"]
        row["flags"] = sorted(set(row["flags"]) | set(facts.get("flags", [])))
        rows.append(row)
    return rows


def probe_tools(specs: Iterable[ToolSpec], env: Env, *, quick: bool = False,
                deadline: float = DEADLINE_S, workers: int = WORKERS) -> list[dict]:
    """Probe every spec; version commands run in parallel under one deadline."""
    spec_list = list(specs)
    per_spec = [(spec, probe_tool(spec, env)) for spec in spec_list]
    jobs = []
    for spec, rows in per_spec:
        for row in rows:
            if row["found"] and not row["version"] and spec.version is not None and not quick:
                jobs.append((spec, row))
    if jobs:
        _run_jobs(jobs, env, deadline, workers)
    return [row for _, rows in per_spec for row in rows]


def _run_jobs(jobs: list[tuple[ToolSpec, dict]], env: Env, deadline: float, workers: int) -> None:
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {pool.submit(_run_version, spec, Cand(row["path"], row["source"]), env): (spec, row)
                   for spec, row in jobs}
        done, pending = wait(futures, timeout=deadline)
        for future in done:
            spec, row = futures[future]
            _apply(row, spec, future.result())
        for future in pending:
            future.cancel()
            futures[future][1]["error"] = "timeout"
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _apply(row: dict, spec: ToolSpec, result: dict) -> None:
    row["version"] = result.get("version")
    row["version_raw"] = result.get("raw")
    row["error"] = result.get("error")
    row["version_cmd"] = " ".join(["<exe>", *(spec.version or ())])
    row["cost"] = spec.cost
