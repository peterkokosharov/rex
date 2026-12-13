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
* ``long_command`` (with ``command_lines`` / ``command_chars`` / ``command_segments``): the command has more than 20
  lines, 2000 characters or 10 segments (pipes counted): the page shows the counts next to Allow;
* ``inner_shell``: the command starts another shell (``bash -c``, ``eval``, ``xargs sh``, ``cmd /c``, ...);
  ``encoded_command`` (``powershell -EncodedCommand`` under any prefix) and ``decoded_exec`` (a decoder whose output is
  executed) are unreadable and set ``deny_only``; ``downloads_code``: a downloader whose output is executed
  (see ``jsonl_inner``);
* ``truncated``: for EVERY tool, the card does not show all of the content: a cut marker of any kind in the
  detail (``... (truncated)``, ``... N more lines``, ...), ANY string argument (any key, any depth) that summary +
  detail do not show exactly, or a true boolean / non-zero number whose name and value are not shown; the page then offers Deny only, and the server refuses an allow answer.

Other tools (file diffs) keep masked text.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ai_runtime_rex.textmask import mask_deep, mask_text
from .jsonl_reveal import BADGE, collapse_padding, nonascii_command_name, reveal
from .jsonl_inner import shell_risks
from .jsonl_segments import LINE_BREAKS_RE, Command, analyse, last_line, last_segment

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


def _scalars(value: Any, key: str = "") -> list[tuple[str, Any]]:
    """(key, value) of every non-string scalar that changes behaviour (true booleans, non-zero numbers) at any depth."""
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in _scalars(v, str(k))]
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in _scalars(v, key)]
    if isinstance(value, (bool, int, float)) and value:
        return [(key, value)]
    return []


def _shown(text: str, summary: str, detail: str) -> bool:
    """True when the card shows ``text`` exactly: as a substring of the summary or detail (one trailing line end
    may be missing), JSON-escaped in the detail, or - for a diff that prefixes its lines - every non-blank line in
    order. No stripping, no line limit (the lengths are compared first)."""
    trimmed = text[:-1] if text.endswith("\n") else text
    if any(v in detail or v in summary for v in (text, trimmed)) or json.dumps(text, ensure_ascii=False)[1:-1] in detail:
        return True
    lines = trimmed.split("\n")
    if len(lines) < 2 or sum(len(ln) for ln in lines) > len(detail):
        return False
    pos = 0
    for ln in lines:
        if ln.strip():
            pos = detail.find(ln, pos)
            if pos < 0:
                return False
            pos += len(ln)
    return True


def truncated(summary: str, detail: str, args: dict[str, Any]) -> bool:
    """True when the card does not show everything: a cut marker, any string argument (any key, any depth) that
    summary + detail do not contain exactly, or a behaviour-changing number / true boolean whose name and value
    the card does not show."""
    if CUT_MARKER_RE.search(detail) or CUT_MARKER_RE.search(summary):
        return True
    if any(t and not _shown(t, summary, detail) for t in _strings(args)):
        return True
    both = summary + "\n" + detail
    return any(k not in both or json.dumps(v) not in both for k, v in _scalars(args))


LONG_LINES, LONG_CHARS, LONG_PARTS = 20, 2000, 10     # a command above any of these is flagged ``long_command``


def _structure_note(summary: str, cmd: Command, text: str) -> str:
    """``summary`` plus the structure of a command of 2 or more LINES or segments: always the counts (the line count
    comes from the text itself, whatever the parser decided) and the last non-trivial line (or segment) that differs
    from the first (never judged by what the summary already contains). Separators other than ``\\n`` (``\\v``,
    U+2028, a lone ``\\r`` ...) count as lines here too, though bash does not break at them."""
    shown_lines = max(cmd.lines, len(LINE_BREAKS_RE.split(text)))
    if shown_lines < 2 and len(cmd.segments) < 2:
        return summary
    fed = f", +{cmd.fed_lines} lines fed to {cmd.fed_to}" if cmd.fed_lines else ""
    note = (f" ... ⟦+{max(cmd.parts, shown_lines) - 1} more lines/segments, {shown_lines} lines, "
            f"{cmd.chars} chars{fed}⟧")
    last = collapse_padding(last_line(text) if shown_lines >= 2 else last_segment(cmd))[0]
    if last:
        note += " ... " + (last if len(last) <= 100 else last[:100] + "...")
    return summary + note


def _is_long(cmd: Command) -> bool:
    return cmd.lines > LONG_LINES or cmd.chars > LONG_CHARS or cmd.parts + cmd.fed_lines > LONG_PARTS


def _command_flags(text: str, summary: str) -> tuple[str, dict[str, Any]]:
    """The summary with the structure note, and the flags that come from the command text."""
    cmd = analyse(text)
    flags: dict[str, Any] = {}
    if _is_long(cmd):
        flags.update(long_command=True, command_lines=cmd.lines, command_chars=cmd.chars,
                     command_segments=cmd.parts + cmd.fed_lines)
    risks = shell_risks(text)
    if risks.inner:
        flags["inner_shell"] = True
    if risks.encoded:
        flags.update(encoded_command=True, deny_only=True)     # unreadable: Deny is the only answer
    if risks.decoded_exec:
        flags.update(decoded_exec=True, deny_only=True)
    if risks.downloads:
        flags["downloads_code"] = True
    return _structure_note(summary, cmd, text), flags


def approval_card(tool: str, summary: str, detail: str, args: dict[str, Any]) -> dict[str, Any]:
    """The text fields of a ``permission`` event (summary, detail, args and the flags of the module docstring)."""
    flags: dict[str, Any] = {}
    raw = runs_something(tool, args)
    if raw:
        secret = mask_text(summary) != summary or mask_text(detail) != detail or mask_deep(args) != args
    else:
        masked = mask_text(summary), mask_text(detail), mask_deep(args)
        secret = masked != (summary, detail, args)
        summary, detail, args = masked
    if secret:
        flags["has_secret"] = True
    if truncated(summary, detail, args):
        flags["truncated"] = True
    if raw and nonascii_command_name(command_text(args)):
        flags["nonascii_command"] = True
    summary, pad_summary = collapse_padding(summary)
    detail, pad_detail = collapse_padding(detail)
    if raw and command_text(args):
        summary, more = _command_flags(command_text(args), summary)
        flags.update(more)
    summary, hid_summary = reveal(summary, raw)
    detail, hid_detail = reveal(detail, raw)
    if pad_summary or pad_detail or hid_summary or hid_detail or BADGE in summary or BADGE in detail:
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
