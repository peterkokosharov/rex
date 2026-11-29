# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Public-repo hygiene: the owner's private tools are never named in tracked files.

The words are built from pieces so this file does not contain them itself. Matching is case-insensitive and on
whole words only, so ordinary words that contain the letters (e.g. "synchronization") never match.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ("ro" + "ni",)
PATTERN = re.compile(r"\b(?:" + "|".join(PRIVATE) + r")\b", re.IGNORECASE)


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, timeout=60,
                         stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def find_private_names(text: str) -> list[int]:
    """Line numbers (1-based) that name a private tool."""
    return [n for n, line in enumerate(text.splitlines(), 1) if PATTERN.search(line)]


def test_no_private_tool_name_in_tracked_files():
    hits = []
    for rel in _tracked():
        path = ROOT / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        hits += [f"{rel}:{n}" for n in find_private_names(text)]
        hits += [rel] if PATTERN.search(rel) else []
    assert not hits, "private tool named in the public repo (use a neutral word):\n" + "\n".join(hits)


def test_matcher_whole_words_only():
    word = PRIVATE[0]
    assert find_private_names(f"x\nthe {word.upper()} guard\n{word}'s rule\n") == [2, 3]
    assert find_private_names("synchronization, chronic, ironing, electronics\n") == []
