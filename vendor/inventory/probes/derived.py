# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Findings derived from probed rows (no probing of their own): browser/driver major mismatch (the commonest
Selenium failure) and the ``~/tools`` folders no catalog row accounts for."""

from __future__ import annotations

import fnmatch
import posixpath

from ..catalog import CATALOG
from .env import Env
from .find import TOOLS_FOLDER, norm

PAIRS = (("edge", "msedgedriver"), ("chrome", "chromedriver"))


def _major(version: str | None) -> str | None:
    return version.split(".")[0] if version else None


def browser_driver_findings(tools: list[dict]) -> list[dict]:
    """A finding per browser whose major version differs from every driver of its family that was found."""
    found: dict[str, list[dict]] = {}
    for tool in tools:
        if tool.get("found"):
            found.setdefault(tool["name"], []).append(tool)
    out = []
    for browser, driver in PAIRS:
        majors = {_major(t.get("version")) for t in found.get(browser, [])} - {None}
        driver_majors = {_major(t.get("version")) for t in found.get(driver, [])} - {None}
        if majors and driver_majors and not majors & driver_majors:
            out.append({"code": "browser-driver-mismatch", "message":
                        f"{browser} major {'/'.join(sorted(majors))} but {driver} major "
                        f"{'/'.join(sorted(driver_majors))}: Selenium will refuse to start the browser"})
    return out


def unmatched_tools_folders(env: Env, tools: list[dict]) -> list[str]:
    """Names of the ``~/tools`` sub-folders that no catalog row matches and no found tool lives in (names only)."""
    if not env.home:
        return []
    root = f"{norm(env.home).rstrip('/')}/{TOOLS_FOLDER}"
    from glob import escape
    patterns = [p.lower() for spec in CATALOG for p in (*spec.tools_dirs, *(f"{n}*" for n in spec.names))]
    used = [norm(t["path"]).lower() for t in tools if t.get("found") and t.get("path")]
    out = []
    for folder in env.glob(f"{escape(root)}/*"):
        if not env.is_dir(folder):
            continue
        name = posixpath.basename(norm(folder))
        if any(fnmatch.fnmatchcase(name.lower(), p) for p in patterns) or any(
                u.startswith(norm(folder).lower() + "/") for u in used):
            continue
        out.append(name)
    return sorted(out)
