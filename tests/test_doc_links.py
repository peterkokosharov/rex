#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Documentation links point at files that exist (cleanup step 1).

Checked: every relative Markdown link ``[text](path)`` in the root documents and the current docs folders
(``docs/``, ``docs/design``, ``docs/plans``, ``docs/architecture``), and every back-quoted repository path ending in
``.md`` in ``README.md`` and ``docs/INDEX.md``. Fenced code blocks and inline code are not links. ``docs/history``
and the review reports are records and are not checked. Paths of other repositories (kiko, the TUI toolkit) must be
written as plain text naming that repository, never as links.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOT_DOCS = ("README.md", "AGENTS.md", "RELEASE.md", "TESTING.md")
DOC_DIRS = ("docs", "docs/design", "docs/plans", "docs/architecture")
INDEX_DOCS = ("README.md", "docs/INDEX.md")

FENCE = re.compile(r"```.*?```", re.S)
INLINE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
QUOTED_MD = re.compile(r"`((?:docs/)?[A-Za-z0-9_./-]+\.md)`")


def _documents() -> list[Path]:
    files = [ROOT / name for name in ROOT_DOCS if (ROOT / name).is_file()]
    for folder in DOC_DIRS:
        files.extend(sorted((ROOT / folder).glob("*.md")))
    return files


def _broken_links(path: Path) -> list[str]:
    text = INLINE.sub("", FENCE.sub("", path.read_text(encoding="utf-8")))
    bad = []
    for match in LINK.finditer(text):
        target = match.group(1)
        if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
            continue
        rel = target.split("#", 1)[0]
        if rel and not (path.parent / rel).exists():
            bad.append(f"{path.relative_to(ROOT).as_posix()}: {target}")
    return bad


def test_relative_markdown_links_resolve():
    bad = [b for doc in _documents() for b in _broken_links(doc)]
    assert not bad, "broken documentation links:\n" + "\n".join(bad)


def test_index_and_readme_name_existing_documents():
    bad = []
    for name in INDEX_DOCS:
        path = ROOT / name
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for match in QUOTED_MD.finditer(text):
            rel = match.group(1)
            if "*" in rel:
                continue
            if not ((ROOT / rel).exists() or (path.parent / rel).exists()):
                bad.append(f"{name}: {rel}")
    assert not bad, "documents named but missing:\n" + "\n".join(bad)
