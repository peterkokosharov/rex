# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
# Licensed under MIT License

"""The end of a copy session: nothing unsaved goes with the volume.

A mark (an empty file ``copy-sessions/kept/<volume>``, so it needs no disk space) is set before the last sync and
removed only when everything is applied or saved. While it is there the start-up sweep leaves the volume alone, the
next start names it, and no new session takes its name. Only the user ends that: remove the volume and the mark.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import copyvol
from .changeset import Entry

KEPT = "kept"


def _marks(session_dir: Path) -> Path:
    return session_dir.parent / KEPT


def mark_kept(session_dir: Path, volume: str) -> bool:
    try:
        _marks(session_dir).mkdir(parents=True, exist_ok=True)
        (_marks(session_dir) / volume).touch()
        return True
    except OSError:
        return False


def unmark(session_dir: Path, volume: str) -> None:
    try:
        (_marks(session_dir) / volume).unlink(missing_ok=True)
    except OSError:
        pass  # the next start drops a mark whose volume is gone


def kept_volumes(session_dir: Path) -> set[str]:
    try:
        return {p.name for p in _marks(session_dir).iterdir()}
    except OSError:
        return set()


def free_names(session_dir: Path) -> tuple[str, str]:
    """(workspace volume, state volume) of a new session: never the names of a kept one (a pid comes again)."""
    kept, number = kept_volumes(session_dir), 1
    while copyvol.volume_name(number=number) in kept:
        number += 1
    return copyvol.volume_name(number=number), copyvol.volume_name(number=number, state=True)


def kept_message(engine: str, image: str, session_dir: Path, volume: str, why: str) -> str:
    tar = session_dir.parent.parent / f"{volume}.tar"  # the state folder: not into the project
    engine = f'"{engine}"' if " " in engine else engine
    return (f"ai-rex: {why}: the copy volume {volume} is KEPT\n"
            f"  copy the files out: {engine} run --rm --network none --read-only --user 1000:1000 -v "
            f"{volume}:/workspace:ro --entrypoint tar {image} -c -f - -C /workspace . > \"{tar}\"\n"
            f"  remove it when done: {engine} volume rm {volume} {volume}-state\n"
            f"  and then, to end this note, delete {_marks(session_dir) / volume}\n")


def announce_kept(engine: str, image: str, session_dir: Path) -> None:
    """At a start: one note per kept volume. A mark is never dropped here: a volume this engine does not list may be
    another engine's, and without its mark that engine's next sweep would remove it."""
    for volume in sorted(kept_volumes(session_dir)):
        sys.stderr.write(kept_message(engine, image, session_dir, volume, "unsaved work of an earlier session"))


def set_aside(session: Any, client: Any, entries: list[Entry], deletes: list[Entry], report: Any, tools: Any) -> None:
    """The last sync: what is not applied is saved under ``held/``, the deletions are listed there, and what cannot
    be saved goes to ``report.unsaved``. ``tools``: (``changeset.fetch_files``, ``copyapply.save_copy``)."""
    fetch, save = tools
    files = [e for e in entries if e.op != "del"]
    if sum(e.size for e in files) > session.settings.sync_max_bytes:  # do not fill the host disk: the volume stays
        report.unsaved.extend(e.path for e in files)
        report.notes.append(f"{len(files)} file(s) above sync_max_bytes were not saved here; they stay in the volume")
        files = []
    gone = [e.path for e in (*entries, *deletes) if e.op == "del"]
    if not files and not gone:
        return
    held = session._dir("held")
    stage = Path(tempfile.mkdtemp(prefix="stage-", dir=session._ensure_dir()))
    try:
        fetched = fetch(session.engine, client.container_name, files, stage, session.settings.timeout)
        for entry in files:
            staged = fetched.staged.get(entry.path)
            try:
                if staged is None:
                    raise OSError(fetched.problems.get(entry.path, "not fetched"))
                save(held, entry.path, staged)
            except OSError as e:
                report.unsaved.append(entry.path)
                report.notes.append(f"NOT saved: {entry.path} ({e})")
        if files:
            report.notes.append(f"not applied to the host; saved under {held}")
        if gone:
            listing = stage / "deletions"
            listing.write_text("".join(f"{name}\n" for name in gone), encoding="utf-8", errors="replace")
            report.notes.append(f"{len(gone)} deletion(s) not applied, listed in "
                                f"{save(held, 'DELETIONS-NOT-APPLIED.txt', listing)}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
