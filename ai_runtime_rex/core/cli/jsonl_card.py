# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The text of an approval card (``permission`` event) and of ``tool_start`` args, for the JSONL bridge.

Owner decision (rex web round 6): approval shows the RAW command; masking protects stored text. A masker cannot
follow every shell's parsing (brace expansion, quoting), and an approver must see what he approves. So a card of a
tool that runs something (a shell tool, an ``mcp__*`` tool, any tool with a string ``command`` / ``cmd`` /
``script`` / ``code`` / ``input`` / ``argv`` / ``query`` / ``sql`` / ``shell`` / ``exec`` argument) carries summary,
detail and args as they are, with these flags (each only present when true):

* ``has_secret``: masking would have changed something (the page adds "contains a secret-looking value");
* ``has_hidden``: the text holds control / format / bidi / odd-space / invisible characters (and, on a raw card,
  a right-to-left letter, a character that NFKC changes (full-width ``ｒｍ``, U+2215, U+2024), any non-ASCII
  character in a URL host / e-mail domain / well-known ``name.tld`` host, the non-ASCII letters of a token that
  mixes scripts (``gіthub.com``, ``rм``), and a command name written only with Latin look-alike letters (``ѕуѕ``);
  other whole-script words stay plain, so ``git commit -m "поправка"`` is readable);
  they are shown as visible badges such as ``⟦U+202E⟧`` in summary and detail (``\\n`` and ``\\t`` and a ``\\r``
  before ``\\n`` stay);
* ``nonascii_command`` (soft): the command name (first word of a pipeline segment) of a raw card is not ASCII;
* ``truncated``: for EVERY tool, the card does not show all of the content: a cut marker of any kind in the
  detail (``... (truncated)``, ``... N more lines``, ...), or ANY string argument (any key, any depth) that is not
  shown in full by summary + detail; the page then offers Deny only, and the server refuses an allow answer.

Other tools (file diffs) keep masked text.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ai_runtime_rex.textmask import mask_deep, mask_text
from .jsonl_reveal import BADGE, nonascii_command_name, reveal

SHELL_TOOLS = frozenset({"bash", "git"})   # tools whose arguments are a command line that will run
COMMAND_KEYS = ("command", "cmd", "script", "code", "input", "argv", "query", "sql", "shell", "exec")
# Every cut marker the tools and the gate write (gate: "... (truncated)"; edit diff: "... N more lines"; ...).
CUT_MARKER_RE = re.compile(r"(?m)^(?:\.\.\. \((?:description )?truncated[^)\n]*\)|\.\.\. \d+ more lines?"
                           r"|\[\.\.\. truncated[^\]\n]*\]|\[truncated\])[ \t]*$")


def _command_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
        return " ".join(value)
    return ""


def runs_something(tool: str, args: dict[str, Any]) -> bool:
    """True for a tool whose card must show the raw text (see the module docstring)."""
    return (tool in SHELL_TOOLS or tool.startswith("mcp__")
            or any(_command_value(args.get(k)) for k in COMMAND_KEYS))


def reveal_deep(value: Any, strict: bool = False) -> tuple[Any, bool]:
    """``value`` (dicts, lists, strings) with :func:`reveal` applied to every string, and whether any changed."""
    if isinstance(value, str):
        return reveal(value, strict)
    if isinstance(value, dict):
        found, out = False, {}
        for k, v in value.items():
            out[k], hit = reveal_deep(v, strict)
            found = found or hit
        return out, found
    if isinstance(value, list):
        pairs = [reveal_deep(v, strict) for v in value]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    return value, False


def command_text(args: dict[str, Any]) -> str:
    """The command-like argument, or ""."""
    for key in COMMAND_KEYS:
        text = _command_value(args.get(key))
        if text:
            return text
    return ""


def _strings(value: Any) -> list[str]:
    """Every string inside ``value`` (dict values, list items, any depth)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _strings(v)]
    return []


def _shown(text: str, summary: str, detail: str) -> bool:
    """True when the card shows ``text`` (ignoring surrounding whitespace): whole, JSON-escaped, or every line of it
    (a diff prefixes its lines)."""
    text = text.strip()
    if text in detail or text in summary or json.dumps(text, ensure_ascii=False)[1:-1] in detail:
        return True
    if len(text) > len(detail):
        return False
    lines = [ln.strip() for ln in text.splitlines()[:5000] if ln.strip()]
    if not lines:
        return True
    return len(lines) > 1 and all(ln in detail or ln in summary for ln in lines)


def truncated(summary: str, detail: str, args: dict[str, Any]) -> bool:
    """True when the card does not show everything: a cut marker, or any string argument (any key, any depth)
    that summary + detail do not contain in full. Numbers and booleans are not strings and are exempt."""
    if CUT_MARKER_RE.search(detail) or CUT_MARKER_RE.search(summary):
        return True
    return any(t and not _shown(t, summary, detail) for t in _strings(args))


def approval_card(tool: str, summary: str, detail: str, args: dict[str, Any]) -> dict[str, Any]:
    """The text fields of a ``permission`` event (summary, detail, args and the flags of the module docstring)."""
    flags: dict[str, bool] = {}
    raw = runs_something(tool, args)
    if raw:
        if mask_text(summary) != summary or mask_text(detail) != detail or mask_deep(args) != args:
            flags["has_secret"] = True
    else:
        summary, detail, args = mask_text(summary), mask_text(detail), mask_deep(args)
    if truncated(summary, detail, args):
        flags["truncated"] = True
    if raw and nonascii_command_name(command_text(args)):
        flags["nonascii_command"] = True
    summary, hid_summary = reveal(summary, raw)
    detail, hid_detail = reveal(detail, raw)
    if hid_summary or hid_detail or BADGE in summary or BADGE in detail:
        flags["has_hidden"] = True
    return {"summary": summary, "detail": detail, "args": args, **flags}


def start_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The ``tool_start`` fields: raw args for a tool that runs something (plus ``has_secret``), else masked;
    hidden characters in the shown strings are badges either way (``has_hidden``)."""
    raw = runs_something(name, args)
    flags: dict[str, bool] = {}
    if raw:
        if mask_deep(args) != args:
            flags["has_secret"] = True
    else:
        args = mask_deep(args)
    shown, hidden = reveal_deep(args, raw)
    if hidden:
        flags["has_hidden"] = True
    return {"args": shown, **flags}
