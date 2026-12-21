# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Argument sanity before any rule runs (security step 7b, fail closed).

A tool call whose arguments are not what the tool expects is denied, never reinterpreted: ``str(["rm", "-rf"])``
is a harmless-looking bracket word to the scanner, while the tool might receive the list. A lone surrogate cannot
be encoded (it crashed the skip-mode log line), and NUL ends a path in the operating system, so both are denied in
every string of the arguments (NUL stays allowed in file content: ``new_string`` and friends).
"""

from __future__ import annotations

import re
from typing import Any, Mapping

_BAD = re.compile("[\ud800-\udfff]")
_CONTENT_KEYS = {"new_string", "old_string", "old_str", "new_str", "content", "text"}   # file content may hold NUL
# Per tool: keys that must be text when present. REQUIRED_TEXT keys also refuse None.
_TEXT = {
    "bash": ("command", "cwd"),
    "fileops": ("operation", "path", "root", "pattern", "glob", "src", "dest"),
    "edit": ("path", "old_string", "new_string"),
    "webfetch": ("url",),
    "git": ("operation", "branch", "cwd", "message"),
}
_REQUIRED_TEXT = {("bash", "command"), ("webfetch", "url"), ("edit", "path")}


def _string_problem(value: Any, key: str) -> bool:
    return bool(_BAD.search(value)) or ("\x00" in value and key not in _CONTENT_KEYS)


def _walk(value: Any, key: str = "") -> str | None:
    """A reason when a string inside ``value`` (also dict keys, nested lists) holds a lone surrogate or NUL."""
    if isinstance(value, str):
        return "lone surrogate or NUL character" if _string_problem(value, key) else None
    if isinstance(value, Mapping):
        for k, v in value.items():
            found = _walk(k) or _walk(v, k if isinstance(k, str) else "")
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _walk(item, key)
            if found:
                return found
    return None


def arg_problem(tool: Any, args: Any) -> str | None:
    """The refusal text when the call's arguments are malformed, else None."""
    if not isinstance(tool, str) or _walk(tool):
        return "Permission denied (invalid tool name)"
    if args is not None and not isinstance(args, Mapping):
        return f"Permission denied (invalid argument type: arguments are {type(args).__name__}, not a mapping)"
    args = args or {}
    for key in _TEXT.get(tool, ()):
        if key in args and not isinstance(args[key], str) and (args[key] is not None or (tool, key) in _REQUIRED_TEXT):
            return f"Permission denied (invalid argument type: {tool}.{key} must be text, not {type(args[key]).__name__})"
    files = args.get("files")
    if tool == "git" and files is not None and not isinstance(files, str) and not (
            isinstance(files, (list, tuple)) and all(isinstance(f, str) for f in files)):
        return "Permission denied (invalid argument type: git.files must be text or a list of text)"
    found = _walk(args)
    return f"Permission denied (invalid argument: {found})" if found else None
