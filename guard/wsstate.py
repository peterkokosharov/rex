# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Copy mode inside the guard container: the change list against the manifest of the last sync (design
2026-12-01, section 3). The container is untrusted: a lying answer can only hide its own changes; the host checks
everything it writes. Standard library only (this file is copied into the image next to entrypoint.py)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any


class WorkspaceError(Exception):
    """A copy-mode problem with a JSON-RPC error code (the entrypoint turns it into a GuardError)."""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)

_MANIFEST_NAME = "manifest.json"
STATE_DIR = "/var/lib/rex-copy"  # a volume of its own, not under /workspace (GUARD_STATE_DIR overrides, for tests)
_MAX_CHANGES = 100000
_GIT_SHORT = re.compile(r"^git~\d")


def _is_git_name(component: str) -> bool:
    """A component that names .git on some file system (same rule as the host: case, dots, spaces, git~1)."""
    folded = unicodedata.normalize("NFKC", component).casefold().rstrip(". ")
    return folded == ".git" or bool(_GIT_SHORT.match(folded))


def _kind(mode: int) -> str:
    if stat.S_ISREG(mode):
        return "f"
    return "l" if stat.S_ISLNK(mode) else "o"


def _key(rel: str) -> tuple[str, bool]:
    """The name as JSON-safe text, and whether it was valid UTF-8 (an invalid one is reported as kind x)."""
    try:
        rel.encode("utf-8")
        return rel, True
    except UnicodeEncodeError:
        return rel.encode("utf-8", "backslashreplace").decode("ascii"), False


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan_entry(path: Path, rel: str, found: dict[str, list[Any]], force: str = "") -> None:
    try:
        st = os.lstat(path)
    except OSError:
        return
    key, valid = _key(rel)
    kind = force or (_kind(st.st_mode) if valid else "x")
    found[key] = [kind, st.st_size if kind == "f" else 0, st.st_mtime_ns, ""]


def _scan(root: Path) -> dict[str, list[Any]]:
    """``{relative name: [kind, size, mtime_ns, ""]}`` of everything under ``root``; a git-named
    folder or file is one entry of kind g, never entered. A symlink to a folder is one entry (never followed)."""
    found: dict[str, list[Any]] = {}
    for here, dirs, files in os.walk(root, followlinks=False):
        base = Path(here)
        rel_base = base.relative_to(root).as_posix()
        prefix = "" if rel_base == "." else rel_base + "/"
        keep = []
        for d in dirs:
            if _is_git_name(d):
                _scan_entry(base / d, prefix + d, found, "g")  # reported so the host can refuse it visibly
                continue
            if (base / d).is_symlink():
                _scan_entry(base / d, prefix + d, found)
            else:
                keep.append(d)
        dirs[:] = keep
        for f in files:
            _scan_entry(base / f, prefix + f, found, "g" if _is_git_name(f) else "")
    return found


class _CopyState:
    """The manifest of what the host has already been told about. It is kept in memory and written to the state
    volume (outside ``/workspace``) so a guard restart keeps it: an agent that deletes the file cannot break the
    running guard, and a restart without the file is an error (the first container is the only one that may
    start without it)."""

    def __init__(self, workspace: Path, state_dir: Path | None = None) -> None:
        self.workspace = workspace
        self.file = Path(state_dir if state_dir is not None else STATE_DIR) / _MANIFEST_NAME
        self.manifest: dict[str, list[Any]] | None = None

    def load(self) -> dict[str, list[Any]]:
        if self.manifest is None:
            try:
                data = json.loads(self.file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise WorkspaceError(-32030, "copy manifest missing or damaged; sync is not possible") from None
            if not isinstance(data, dict):
                raise WorkspaceError(-32030, "copy manifest damaged; sync is not possible")
            self.manifest = data
        return self.manifest

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(_MANIFEST_NAME + ".tmp")
        tmp.write_text(json.dumps(self.manifest or {}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.file)

    def ensure_snapshot(self, first: bool = True) -> None:
        """At guard start: the first container of a session records the loaded state (stat only); a restart keeps
        the manifest and, when it is gone, records nothing (``load`` then fails: unsynced work would be hidden)."""
        if first and not self.file.exists():
            self.manifest = _scan(self.workspace)
            self.save()

    def changes(self, max_file_bytes: int) -> list[dict[str, Any]]:
        manifest = self.load()
        now = _scan(self.workspace)
        out: list[dict[str, Any]] = []
        for rel, cur in now.items():
            old = manifest.get(rel)
            if old is not None and old[:3] == cur[:3]:
                continue
            entry = self._entry(rel, cur, old, max_file_bytes)
            if entry is not None:
                out.append(entry)
        out.extend({"path": r, "op": "del", "kind": old[0], "size": 0, "mtime_ns": 0, "sha256": ""}
                   for r, old in manifest.items() if r not in now)
        if len(out) > _MAX_CHANGES:
            raise WorkspaceError(-32031, f"{len(out)} changed files; sync in smaller steps")
        return out

    def _entry(self, rel: str, cur: list[Any], old: list[Any] | None, max_file_bytes: int) -> dict[str, Any] | None:
        kind, size, mtime = cur[0], cur[1], cur[2]
        digest = ""
        if kind == "f" and size <= max_file_bytes:
            try:
                digest = _sha256(self.workspace / rel)
            except OSError:
                return None
            if old is not None and old[3] and old[3] == digest:
                old[2] = mtime  # only touched: remember the new time, report nothing
                return None
        return {"path": rel, "op": "mod" if old is not None else "add", "kind": kind, "size": size,
                "mtime_ns": mtime, "sha256": digest}

    def ack(self, entries: list[dict[str, Any]]) -> int:
        """The host has dealt with these entries (listing-time values): they become the new baseline."""
        manifest = self.load()
        for e in entries:
            rel = e.get("path")
            if not isinstance(rel, str):
                continue
            if e.get("op") == "del":
                manifest.pop(rel, None)
            else:
                manifest[rel] = [str(e.get("kind", "f")), int(e.get("size", 0)), int(e.get("mtime_ns", 0)),
                                 str(e.get("sha256", ""))]
        self.save()
        return len(entries)
