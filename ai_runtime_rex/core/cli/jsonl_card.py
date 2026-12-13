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
  a right-to-left letter, and the non-ASCII letters of a token that mixes scripts such as Latin + Cyrillic: a
  look-alike in ``gіthub.com`` or ``rм`` is not what it seems; a token that is wholly Cyrillic, Greek ... is plain
  text, so ``git commit -m "поправка"`` stays readable);
  they are shown as visible badges such as ``⟦U+202E⟧`` in summary and detail (``\\n`` and ``\\t`` and a ``\\r``
  before ``\\n`` stay);
* ``nonascii_command`` (soft): the command name (first word of a pipeline segment) of a raw card is not ASCII;
* ``truncated``: for EVERY tool, the card does not show all of the content (the detail ends in the truncated
  marker, or a content / command argument is longer than what is shown); the page then offers Deny only, and the
  server refuses an allow answer.

Other tools (file diffs) keep masked text.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from ai_runtime_rex.textmask import mask_deep, mask_text

SHELL_TOOLS = frozenset({"bash", "git"})   # tools whose arguments are a command line that will run
COMMAND_KEYS = ("command", "cmd", "script", "code", "input", "argv", "query", "sql", "shell", "exec")
# Arguments whose full text an approver must see (a note like ``description`` is not one of them).
CONTENT_KEYS = frozenset(COMMAND_KEYS) | {"content", "old_str", "new_str", "text", "data", "body", "patch", "diff",
                                          "url"}
TRUNCATED_MARK = "... (truncated)"
BADGE = "⟦U+"
# Invisible although not Cf: combining grapheme joiner, Hangul fillers, braille blank, variation selectors, tags.
_INVISIBLE = frozenset({0x034F, 0x115F, 0x1160, 0x3164, 0x2800}) | set(range(0xFE00, 0xFE10)) | set(
    range(0xE0000, 0xE0080))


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


def _hidden(ch: str) -> bool:
    """Invisible, format, bidi, filler and odd-space characters (every card), and right-to-left letters."""
    if ch in "\n\t" or " " <= ch < "\x7f":
        return False
    cat = unicodedata.category(ch)
    return (cat in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs") or (cat == "Zs" and ch != " ") or ord(ch) in _INVISIBLE
            or unicodedata.bidirectional(ch) in ("R", "AL"))


_TOKEN_RE = re.compile(r"[^\s;&|<>()`$'\"\\=,:/@.{}\[\]!*?~+-]+")


def _script(ch: str) -> str:
    """The script of a letter: ``LATIN`` for ASCII letters, else the first word of its Unicode name."""
    if ch.isascii():
        return "LATIN"
    try:
        return unicodedata.name(ch).split()[0]
    except ValueError:
        return "UNKNOWN"


def _mixed_script_spans(text: str) -> list[tuple[int, int]]:
    """Spans of the tokens (split on whitespace, shell metacharacters and URL / path punctuation) whose letters
    come from more than one script (ASCII letters count as Latin)."""
    spans = []
    for m in _TOKEN_RE.finditer(text):
        word = m.group(0)
        if not word.isascii() and len({_script(c) for c in word if c.isalpha()}) > 1:
            spans.append((m.start(), m.end()))
    return spans


def reveal(text: str, strict: bool = False) -> tuple[str, bool]:
    """``text`` with every hidden character replaced by a badge ``⟦U+XXXX⟧``; True when something was replaced.
    A ``\\r`` that ends a ``\\r\\n`` stays; a lone ``\\r`` becomes a badge. ``strict`` (a raw card) also badges the
    non-ASCII characters of a token that mixes scripts; a wholly Cyrillic or Greek word stays plain text."""
    mixed = [False] * len(text)
    if strict and not text.isascii():
        for a, b in _mixed_script_spans(text):
            for i in range(a, b):
                mixed[i] = not text[i].isascii()
    out: list[str] = []
    found = False
    for i, ch in enumerate(text):
        if ch == "\r" and text[i + 1:i + 2] == "\n":
            out.append(ch)
        elif _hidden(ch) or mixed[i]:
            out.append(f"{BADGE}{ord(ch):04X}⟧")
            found = True
        else:
            out.append(ch)
    return "".join(out), found


def nonascii_command_name(text: str) -> bool:
    """True when the first word of a pipeline segment of ``text`` holds a non-ASCII character."""
    if text.isascii():
        return False
    at_start = True
    for m in re.finditer(r"([;&|\n(`]+)|(\s+)|([^\s;&|(`]+)", text):
        if m.group(1):
            at_start = True
        elif m.group(3):
            if at_start and not m.group(3).isascii():
                return True
            at_start = False
    return False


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


def _shown(text: str, summary: str, detail: str) -> bool:
    """True when the card shows ``text``: whole, JSON-escaped, or every line of it (a diff prefixes its lines)."""
    if text in detail or text in summary or json.dumps(text, ensure_ascii=False)[1:-1] in detail:
        return True
    if len(text) > len(detail):
        return False
    lines = [ln.strip() for ln in text.splitlines()[:5000] if ln.strip()]
    return all(ln in detail or ln in summary for ln in lines)


def truncated(summary: str, detail: str, args: dict[str, Any]) -> bool:
    """True when the card does not show everything: the marker, or a content / command argument not shown."""
    if detail.endswith(TRUNCATED_MARK):
        return True
    for key, value in args.items():
        if key in CONTENT_KEYS:
            text = _command_value(value)
            if text and not _shown(text, summary, detail):
                return True
    return False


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
