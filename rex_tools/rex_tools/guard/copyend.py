# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
# Licensed under MIT License

"""The last sync of a copy session: what is not applied is saved."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .changeset import Entry


def set_aside(session: Any, client: Any, entries: list[Entry], deletes: list[Entry], report: Any, tools: Any) -> None:
    """The last sync: what is not applied is saved under ``held/``, the deletions are listed there, and what cannot
    be saved goes to ``report.unsaved``. ``tools``: (``changeset.fetch_files``, ``copyapply.save_copy``)."""
    fetch, save = tools
    files = [e for e in entries if e.op != "del"]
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
        report.notes.append(f"not applied to the host; saved under {held}")
        if gone:
            listing = stage / "deletions"
            listing.write_text("".join(f"{name}\n" for name in gone), encoding="utf-8", errors="replace")
            report.notes.append(f"{len(gone)} deletion(s) not applied, listed in "
                                f"{save(held, 'DELETIONS-NOT-APPLIED.txt', listing)}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
