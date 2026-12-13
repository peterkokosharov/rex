# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The text of an approval card (``permission`` event) and of ``tool_start`` args, for the JSONL bridge.

Owner decision (rex web round 6): approval shows the RAW command; masking protects stored text. A masker cannot
follow every shell's parsing (brace expansion, quoting), and an approver must see what he approves. So a card of a
tool that runs something (a shell tool, an ``mcp__*`` tool, any tool with a ``command`` / ``cmd`` / ``script`` /
``code`` argument) carries summary, detail and args as they are, with these flags (each only present when true):

* ``has_secret``: masking would have changed something (the page adds "contains a secret-looking value");
* ``has_hidden``: the text holds control / format / bidi / odd-space characters; they are shown as visible
  badges such as ``⟦U+202E⟧`` in summary and detail (``\\n`` and ``\\t`` and a ``\\r`` before ``\\n`` stay);
* ``truncated``: the command is longer than the card shows (summary is clipped at 120 characters, detail at
  MAX_DETAIL_CHARS); the page then offers Deny only.

Other tools (file diffs) keep masked text; they get ``has_hidden`` too.
"""

from __future__ import annotations

import json
import unicodedata
from typing import Any

from ai_runtime_rex.textmask import mask_deep, mask_text

SHELL_TOOLS = frozenset({"bash", "git"})   # tools whose arguments are a command line that will run
COMMAND_KEYS = ("command", "cmd", "script", "code")
TRUNCATED_MARK = "... (truncated)"


def runs_something(tool: str, args: dict[str, Any]) -> bool:
    """True for a tool whose card must show the raw text (see the module docstring)."""
    return (tool in SHELL_TOOLS or tool.startswith("mcp__")
            or any(isinstance(args.get(k), str) for k in COMMAND_KEYS))


def _hidden(ch: str) -> bool:
    cat = unicodedata.category(ch)
    if ch in "\n\t":
        return False
    return cat in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs") or (cat == "Zs" and ch != " ")


def reveal(text: str) -> tuple[str, bool]:
    """``text`` with every hidden character replaced by a badge ``⟦U+XXXX⟧``; True when something was replaced.
    A ``\\r`` that ends a ``\\r\\n`` stays; a lone ``\\r`` becomes a badge."""
    out: list[str] = []
    found = False
    for i, ch in enumerate(text):
        if ch == "\r" and text[i + 1:i + 2] == "\n":
            out.append(ch)
        elif _hidden(ch):
            out.append(f"⟦U+{ord(ch):04X}⟧")
            found = True
        else:
            out.append(ch)
    return "".join(out), found


def command_text(args: dict[str, Any]) -> str:
    """The command-like argument, or ""."""
    for key in COMMAND_KEYS:
        if isinstance(args.get(key), str):
            return str(args[key])
    return ""


def _truncated(summary: str, detail: str, args: dict[str, Any]) -> bool:
    if detail.endswith(TRUNCATED_MARK):
        return True
    command = command_text(args)
    if not command:
        return False
    escaped = json.dumps(command, ensure_ascii=False)[1:-1]
    return not (command in detail or escaped in detail or command in summary)


def approval_card(tool: str, summary: str, detail: str, args: dict[str, Any]) -> dict[str, Any]:
    """The text fields of a ``permission`` event (summary, detail, args and the flags of the module docstring)."""
    flags: dict[str, bool] = {}
    if runs_something(tool, args):
        if mask_text(summary) != summary or mask_text(detail) != detail or mask_deep(args) != args:
            flags["has_secret"] = True
        if _truncated(summary, detail, args):
            flags["truncated"] = True
    else:
        summary, detail, args = mask_text(summary), mask_text(detail), mask_deep(args)
    summary, hid_summary = reveal(summary)
    detail, hid_detail = reveal(detail)
    if hid_summary or hid_detail:
        flags["has_hidden"] = True
    return {"summary": summary, "detail": detail, "args": args, **flags}


def start_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The ``tool_start`` fields: raw args for a tool that runs something (plus ``has_secret``), else masked."""
    if runs_something(name, args):
        return {"args": args, **({"has_secret": True} if mask_deep(args) != args else {})}
    return {"args": mask_deep(args)}
