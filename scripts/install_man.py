# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The man page step of scripts/install_ai_rex.py: ``rex.1`` goes to DEST/share/man/man1 and, when the installer
writes wrappers into BIN_DIR, also to BIN_DIR/../share/man/man1 (``~/.local/bin`` -> ``~/.local/share/man/man1``,
which man(1) searches by itself). The copies outside DEST are recorded in DEST/.ai-rex-man; uninstall removes
exactly those. Stdlib only."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

PAGE = "rex.1"
RECORD = ".ai-rex-man"


def install(root: Path, dest: Path, bin_dir: Optional[Path] = None) -> list[Path]:
    """Copy ROOT/docs/man/rex.1 to its places; returns the files written (none when the source is missing)."""
    source = root / "docs" / "man" / PAGE
    if not source.is_file():
        return []
    targets = [dest / "share" / "man" / "man1" / PAGE]
    if bin_dir is not None:
        targets.append(bin_dir.expanduser().absolute().parent / "share" / "man" / "man1" / PAGE)
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    outside = [str(t) for t in targets[1:]]
    (dest / RECORD).write_text("".join(f"{line}\n" for line in outside), encoding="utf-8")
    return targets


def remove(dest: Path) -> list[Path]:
    """Delete the recorded copies outside DEST (only files named rex.1); DEST itself is removed by the caller."""
    record = dest / RECORD
    removed: list[Path] = []
    for line in record.read_text(encoding="utf-8").splitlines() if record.is_file() else []:
        path = Path(line.strip())
        if path.name == PAGE and path.is_file():
            path.unlink()
            removed.append(path)
    return removed
