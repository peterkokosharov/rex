# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The man page step of scripts/install_ai_rex.py: the page is installed as ``ai-rex.1`` (and ``rex.1``) in
DEST/share/man/man1 and, when the installer writes wrappers into BIN_DIR, also in BIN_DIR/../share/man/man1
(``~/.local/bin`` -> ``~/.local/share/man/man1``, which man(1) searches by itself). Outside DEST, ``ai-rex.1`` is
always written, but ``rex.1`` only when no ``rex.1`` is there that this installer did not put there (another
program's page is never overwritten, never deleted). The copies outside DEST are recorded in DEST/.ai-rex-man, one
path per line: that record is the ownership, and uninstall removes exactly those files. Stdlib only."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

PAGE = "rex.1"
ALIAS = "ai-rex.1"  # the name that cannot clash with another program's ``rex``
RECORD = ".ai-rex-man"


def _recorded(dest: Path) -> set[str]:
    record = dest / RECORD
    return {ln.strip() for ln in record.read_text(encoding="utf-8").splitlines() if ln.strip()} if record.is_file() else set()


def install(root: Path, dest: Path, bin_dir: Optional[Path] = None) -> list[Path]:
    """Copy ROOT/docs/man/rex.1 to its places; returns the files written (none when the source is missing)."""
    source = root / "docs" / "man" / PAGE
    if not source.is_file():
        return []
    inside = dest / "share" / "man" / "man1"
    targets = [inside / ALIAS, inside / PAGE]
    ours = _recorded(dest)
    outside: list[Path] = []
    if bin_dir is not None:
        folder = bin_dir.expanduser().absolute().parent / "share" / "man" / "man1"
        outside = [folder / ALIAS]
        if not (folder / PAGE).exists() or str(folder / PAGE) in ours:  # never take over a foreign rex.1
            outside.append(folder / PAGE)
    for target in [*targets, *outside]:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    kept = [t for t in ours if t not in {str(o) for o in outside} and Path(t).is_file()]  # still ours, not rewritten now
    (dest / RECORD).write_text("".join(f"{line}\n" for line in [*kept, *map(str, outside)]), encoding="utf-8")
    return [*targets, *outside]


def remove(dest: Path) -> list[Path]:
    """Delete the recorded copies outside DEST (only files named like our page); DEST itself is removed by the caller."""
    removed: list[Path] = []
    for line in sorted(_recorded(dest)):
        path = Path(line)
        if path.name in (PAGE, ALIAS) and path.is_file():
            path.unlink()
            removed.append(path)
    return removed
