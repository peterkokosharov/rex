# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Name rules of the guard copy mode (design 2026-12-01, section 3): which relative paths may come back from the
container, and which paths never go in or out (every ``.git`` spelling).

Each rule is one small function that returns the reason to refuse a path or None; :func:`check_member_name`
runs them in order. Nothing here touches the disk. Names are POSIX relative paths (``a/b.txt``).
"""

from __future__ import annotations

import re
import unicodedata

_RESERVED = frozenset({"con", "prn", "aux", "nul"}
                      | {f"com{n}" for n in range(1, 10)} | {f"lpt{n}" for n in range(1, 10)})
_ALIAS_83 = re.compile(r"~\d")
_GIT_SHORT = re.compile(r"^git~\d")
_DRIVE = re.compile(r"^[A-Za-z]:")


def _fold(component: str) -> str:
    """The comparison form of one path component: NFKC, case-folded, trailing dots and spaces dropped."""
    return unicodedata.normalize("NFKC", component).casefold().rstrip(". ")


def is_git_component(component: str) -> bool:
    """True when ``component`` names a git folder on some file system (``.git``, ``.GIT``, ``.git.``, ``.git ``)."""
    return _fold(component) == ".git"


def has_git_component(path: str) -> bool:
    """True when any component of the POSIX path ``path`` is a ``.git`` spelling (or a ``git~1`` short name)."""
    for component in path.split("/"):
        if is_git_component(component) or _GIT_SHORT.match(_fold(component)):
            return True
    return False


def _rule_text(name: str) -> str | None:
    if not isinstance(name, str) or not name:
        return "empty name"
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name):
        return "name is not valid UTF-8"
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "control character in name"
    return None


def _rule_shape(name: str) -> str | None:
    if name.startswith("/") or _DRIVE.match(name):
        return "absolute path"
    if "\\" in name:
        return "backslash in name"
    if ":" in name:
        return "colon in name (NTFS stream or drive)"
    return None


def _rule_components(name: str) -> str | None:
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "empty, '.' or '..' component"
    return None


def _rule_git(name: str) -> str | None:
    if has_git_component(name):
        return "path component names .git"
    return None


def _rule_hidden_chars(name: str) -> str | None:
    if any(unicodedata.category(c) == "Cf" for c in name):
        return "invisible format character in name"
    return None


def _component_problem(component: str) -> str | None:
    if component != component.rstrip(". "):
        return "name ends with a dot or space"
    if component.split(".", 1)[0].rstrip(" ").casefold() in _RESERVED:
        return "Windows reserved device name"
    if _ALIAS_83.search(component):
        return "8.3 short-name form (~digit)"
    return None


def _rule_windows(name: str) -> str | None:
    for component in name.split("/"):
        problem = _component_problem(component)
        if problem:
            return problem
    return None


_RULES = (_rule_text, _rule_shape, _rule_components, _rule_git, _rule_hidden_chars, _rule_windows)


def check_member_name(name: str) -> str | None:
    """The reason to refuse ``name`` as a path that comes back from the container; None when it is acceptable."""
    for rule in _RULES:
        problem = rule(name)
        if problem:
            return problem
    return None


def case_collisions(names: list[str]) -> dict[str, str]:
    """``{later name: earlier name}`` for names equal after case folding (only meaningful on a case-insensitive
    host); the first spelling of each is kept, the others are the collisions."""
    seen: dict[str, str] = {}
    out: dict[str, str] = {}
    for name in names:
        key = "/".join(_fold(c) for c in name.split("/"))
        if key in seen and seen[key] != name:
            out[name] = seen[key]
        else:
            seen.setdefault(key, name)
    return out
