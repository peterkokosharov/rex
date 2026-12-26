# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""The way back of the guard copy mode, container side to staging (design 2026-12-01, section 3).

The container lists what changed (``ws.changes``). Every path of that list is checked with the name rules BEFORE
it is put into the ``tar`` command (review fix C); then one ``engine exec ... tar -c`` streams the requested files
and rex reads that stream once, member by member, into a staging folder outside the workspace. Only those staged
bytes are ever shown or written. The container is not paused: a file that changed between the listing and the
fetch no longer matches its listed sha256 and simply waits for the next sync (review fix A, decided: no pause).
"""

from __future__ import annotations

import hashlib
import subprocess
import tarfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .copyin import CopySettings
from .copynames import check_member_name

_OPS = ("add", "mod", "del")
READ_ONLY = "read-only for the agent (docker_guard.read_only)"
_KIND_TEXT = {"g": "git folder: never synced", "l": "symlink", "o": "special file", "x": "name is not valid UTF-8"}


@dataclass(frozen=True)
class Entry:
    """One change the container reports (untrusted values)."""

    path: str
    op: str
    kind: str
    size: int
    mtime_ns: int
    sha256: str

    def as_ack(self) -> dict[str, Any]:
        return {"path": self.path, "op": self.op, "kind": self.kind, "size": self.size,
                "mtime_ns": self.mtime_ns, "sha256": self.sha256}


@dataclass
class Classified:
    """The container's list split by what rex does with each entry."""

    fetch: list[Entry] = field(default_factory=list)
    deletes: list[Entry] = field(default_factory=list)
    big: list[Entry] = field(default_factory=list)
    refused: list[tuple[Entry, str]] = field(default_factory=list)


def parse_entries(raw: Any) -> list[Entry]:
    """Typed entries from the ``ws.changes`` reply; an entry of the wrong shape raises ValueError."""
    if not isinstance(raw, list):
        raise ValueError("the change list is not a list")
    out = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("a change entry is not an object")
        entry = Entry(item.get("path"), item.get("op"), item.get("kind"), item.get("size"),  # type: ignore[arg-type]
                      item.get("mtime_ns"), item.get("sha256"))  # type: ignore[arg-type]
        _check_types(entry)
        out.append(entry)
    return out


def _check_types(e: Entry) -> None:
    ok = (isinstance(e.path, str) and e.op in _OPS and isinstance(e.kind, str) and len(e.kind) == 1
          and isinstance(e.size, int) and not isinstance(e.size, bool) and e.size >= 0
          and isinstance(e.mtime_ns, int) and isinstance(e.sha256, str))
    if not ok:
        raise ValueError(f"a change entry has the wrong shape: {str(e)[:120]}")


def classify(entries: list[Entry], settings: CopySettings) -> Classified:
    """Check every entry before anything is asked of the container. Refused entries carry their reason."""
    out = Classified()
    for e in entries:
        problem = check_member_name(e.path)
        if problem is None and e.kind != "f":
            problem = _KIND_TEXT.get(e.kind, "not a regular file")
        if problem is None and settings.is_read_only(e.path):
            problem = READ_ONLY
        if problem:
            out.refused.append((e, problem))
        elif e.op == "del":
            out.deletes.append(e)
        elif e.size > settings.sync_max_file_bytes:
            out.big.append(e)
        else:
            out.fetch.append(e)
    return out


@dataclass
class Fetched:
    """Result of one fetch: staged file per path, and why a requested path is not there."""

    staged: dict[str, Path] = field(default_factory=dict)
    problems: dict[str, str] = field(default_factory=dict)
    modes: dict[str, int] = field(default_factory=dict)


class _Capped:
    """Reads at most ``limit`` bytes of the stream, then fails: a hostile archive cannot fill memory or disk."""

    def __init__(self, stream: Any, limit: int) -> None:
        self._s = stream
        self._left = limit

    def read(self, size: int = -1) -> bytes:
        data: bytes = self._s.read(size if size is not None and size >= 0 else 1 << 20)
        self._left -= len(data)
        if self._left < 0:
            raise tarfile.ReadError("the archive is larger than the files asked for")
        return data


def _fetch_command(engine: str, container: str) -> list[str]:
    return [engine, "exec", "-i", container, "tar", "-c", "-f", "-", "--null", "--no-recursion", "-T", "-",
            "-C", "/workspace"]


def _feed_names(proc: subprocess.Popen, names: list[str]) -> None:
    stream = proc.stdin
    if stream is None:
        return
    try:
        stream.write(b"\0".join(n.encode("utf-8") for n in names) + b"\0")
        stream.close()
    except (OSError, ValueError):
        pass  # tar exited early: the archive reader reports what is missing


def _stage_member(tar: tarfile.TarFile, member: tarfile.TarInfo, want: Entry, dest: Path) -> str | None:
    """Copy one member to ``dest``; the reason it is unusable, or None."""
    if not member.isreg():
        return "not a regular file in the archive"
    if member.size != want.size:
        return "changed while syncing (size differs from the listing); it comes with the next sync"
    src = tar.extractfile(member)
    if src is None:
        return "unreadable archive member"
    digest = hashlib.sha256()
    with open(dest, "wb") as out:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            digest.update(chunk)
            out.write(chunk)
    if want.sha256 and digest.hexdigest() != want.sha256:  # the guard lists no hash above sync_max_file_bytes
        return "changed while syncing; it comes with the next sync"
    return None


def fetch_files(engine: str, container: str, entries: list[Entry], staging: Path, timeout: float) -> Fetched:
    """Stream ``entries`` (all already classified as fetchable) out of the container into ``staging``."""
    result = Fetched()
    if not entries:
        return result
    wanted = {e.path: e for e in entries}
    cap = sum(e.size for e in entries) + len(entries) * 4096 + (1 << 20)
    proc = subprocess.Popen(_fetch_command(engine, container), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    threading.Thread(target=_feed_names, args=(proc, list(wanted)), daemon=True).start()
    try:
        _read_archive(proc, wanted, staging, result, cap)
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()
    for path in wanted:
        if path not in result.staged and path not in result.problems:
            result.problems[path] = "not in the archive (vanished before the fetch)"
    return result


def _read_archive(proc: subprocess.Popen, wanted: dict[str, Entry], staging: Path, result: Fetched,
                  cap: int) -> None:
    try:
        with tarfile.open(fileobj=_Capped(proc.stdout, cap), mode="r|") as tar:  # type: ignore[call-overload]
            for number, member in enumerate(tar):
                want = wanted.get(member.name)
                if want is None or want.path in result.staged:
                    result.problems[member.name] = "not asked for: ignored"
                    continue
                dest = staging / f"f{number}"
                problem = _stage_member(tar, member, want, dest)
                if problem:
                    result.problems[want.path] = problem
                    dest.unlink(missing_ok=True)
                else:
                    result.staged[want.path] = dest
                    result.modes[want.path] = member.mode
    except (tarfile.TarError, OSError, EOFError) as e:
        for path in wanted:
            if path not in result.staged:
                result.problems.setdefault(path, f"archive error: {e.__class__.__name__}")
