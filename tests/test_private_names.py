# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Public-repo hygiene: the owner's private projects and tools are never named in tracked files.

The words are built from pieces so this file does not contain them itself. Matching is case-insensitive and on
whole words only, so ordinary words that contain the letters (e.g. "synchronization") never match. Both file
contents and file paths are checked. The private toolkit is matched in all spellings (dash or underscore, with or
without the "t", with any suffix such as "_own" or "_DESIGN"); only the public "py-vision-free" / "py_vision_free"
passes. The public projects kiko and kikolib are not on the list.

EXEMPT names the places where a word is part of an unmodified vendored copy (the fix belongs upstream). It is
empty since kikolib comes from PyPI instead of a vendored copy; keep it that way.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = (
    "ro" + "ni", "od" + "oo", "tef" + "ter", r"pi\s+so" + "ft", "lay" + "ka", "strel" + "ka", "zm" + "ey",
    "arch" + "eo", "si" + "si", "las" + "sie", "kir" + "cho", "ewo" + "ods", "arn" + "old", "a1-" + "llm",
    "kiko-" + "identity", "peter" + "k",
)
TOOLKIT = r"py[-_]t?vis" + r"ion(?![-_]free)"
PATTERN = re.compile(r"\b(?:(?:" + "|".join(PRIVATE) + r")\b|" + TOOLKIT + ")", re.IGNORECASE)
EXEMPT: dict[str, str] = {}


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, timeout=60,
                         stdin=subprocess.DEVNULL)
    if out.returncode == 128:
        pytest.skip("not inside a git work tree (export without .git): git ls-files is unavailable")
    assert out.returncode == 0, out.stderr
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def _names(line: str, exempt: str | None) -> list[str]:
    return [m.group(0) for m in PATTERN.finditer(line) if not exempt or m.group(0).lower() != exempt]


def find_private_names(text: str, exempt: str | None = None) -> list[int]:
    """Line numbers (1-based) that name a private project or tool."""
    return [n for n, line in enumerate(text.splitlines(), 1) if _names(line, exempt)]


def test_no_private_name_in_tracked_files():
    hits = []
    for rel in _tracked():
        path = ROOT / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        hits += [f"{rel}:{n}" for n in find_private_names(text, EXEMPT.get(rel))]
        hits += [rel] if PATTERN.search(rel) else []
    assert not hits, "private name in the public repo (use a neutral word):\n" + "\n".join(hits)


def test_matcher_whole_words_only():
    word = PRIVATE[0]
    assert find_private_names(f"x\nthe {word.upper()} guard\n{word}'s rule\n") == [2, 3]
    assert find_private_names("synchronization, chronic, ironing, electronics\n") == []


def test_matcher_covers_every_name_and_path():
    for word in PRIVATE:
        sample = word.replace(r"\s+", " ")
        assert find_private_names(f"see {sample.title()} here\n") == [1], word
        assert PATTERN.search(f"docs/{sample}/notes.md"), word
    near = ("las" + "siez", "si" + "singa", "arn" + "oldo", "arch" + "eology", "lay" + "ka2")
    assert find_private_names(", ".join(near) + "\n") == []


def test_matcher_toolkit_spellings():
    base = "py" + "_tvision"
    for text in (base, base.upper() + "_DESIGN.md", "py" + "-vision", "py" + "_vision_own", "src/" + base + "/x"):
        assert find_private_names(text) == [1], text
    assert find_private_names("py-vision-free and py_vision_free and vendor/py_vision_free/\n") == []


def test_exempt_only_skips_its_own_word():
    word, other = PRIVATE[-1], PRIVATE[1]
    assert find_private_names(f"{word}\n", word) == []
    assert find_private_names(f"{word} {other}\n", word) == [1]
