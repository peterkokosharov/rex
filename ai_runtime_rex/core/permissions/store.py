# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Per-workspace allow-always store (moved out of ``rules.py``, cleanup plan step 9).

One small YAML-like file per workspace, ``<base>/<sha1-of-workspace>.yaml``, holding an ``allow:`` list of rule
strings. ``rules`` re-exports every name.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rex_tools.host import Config


def store_path(workspace: str | os.PathLike[str], base_dir: str | os.PathLike[str] | None = None) -> Path:
    """``<base>/<sha1-of-workspace>.yaml`` (base default ``state_home()/permissions``: ``<install>/state/permissions``
    for a portable install, ``~/.config/ai-rex/permissions`` from a checkout)."""
    from .rules import _norm  # lazy: rules imports this module
    if base_dir:
        base = Path(base_dir)
    else:
        from rex_tools.host import state_home
        base = state_home() / "permissions"
    # SHA-1 only names the store file (a stable short id of the workspace path; not a secret, not an integrity
    # check). SHA-256 would orphan every existing store, so it stays, explicitly marked non-security.
    digest = hashlib.sha1(  # NOSONAR S4790 - file-name id, not security
        _norm(str(workspace)).encode("utf-8"), usedforsecurity=False).hexdigest()
    return base / f"{digest}.yaml"


def load_store(path: Path) -> list[str]:
    """Read allow rules from a store file. Missing or unreadable file = empty."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rules: list[str] = []
    section = ""
    for line in lines:
        head = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(?:#.*)?$", line)
        if head:  # a top-level key starts a section; only "allow:" items count
            section = head.group(1)
            continue
        m = re.match(r"^\s*-\s+(.*)", line)
        if not m or section != "allow":
            continue
        item = m.group(1).rstrip()
        if item.startswith('"'):
            try:
                item = json.loads(item)
            except ValueError:
                continue
        if isinstance(item, str) and item:
            rules.append(item)
    return rules


def save_store(path: Path, rules: list[str]) -> list[str]:
    """Merge ``rules`` into the store file atomically; returns the merged list.

    The current file content is read first, so a second rex process working in
    the same workspace does not lose its rules; the new file is written to a
    temporary file next to it and moved into place with ``os.replace``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = load_store(path)
    for rule in rules:
        if rule not in merged:
            merged.append(rule)
    body = "allow:\n" + "".join(f"  - {json.dumps(r)}\n" for r in merged)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return merged


def apply_permission_store(config: Config, environ: Any = None) -> None:
    """Env-only mode writes nothing outside the workspace: "allow always" answers last for the session, unless
    ``AI_REX_PERMISSIONS_FILE`` names a file that keeps them (an explicit ``permissions.persist`` is kept)."""
    env = os.environ if environ is None else environ
    path = env.get("AI_REX_PERMISSIONS_FILE")
    if path:
        config.set("permissions.store_file", path)
        config.set("permissions.persist", True)
    elif config.get("permissions.persist") is None:
        config.set("permissions.persist", False)
