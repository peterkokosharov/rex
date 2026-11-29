# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""Claude's native call markup.

Over a long task the model sometimes drops the envelope and writes its own native call markup
(function_calls / invoke / parameter tags, optionally namespaced, wrappers sometimes missing or
stray) as plain text (recorded 2026-11-28). It is accepted only when it is the reply's tool part:
the markup runs from the start of a line to the very end of the reply (only closing wrapper tags
may follow the last invoke) and is not inside a ``` code block. Anything else stays prose. The
result is an envelope that goes through validate_envelope like any other.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .errors import ProtocolError
from .request import ToolSpec
from .schema import schema_types, type_ok

_NATIVE_NS = re.escape("antml" + ":")
_NATIVE_TAG_RE = re.compile(r"<\s*(/?)\s*(?:" + _NATIVE_NS + r")?(function_calls|tool_calls|invoke|parameter)"
                            r"(?![A-Za-z0-9_:-])([^<>]*)>")
_NATIVE_NAME_RE = re.compile(r'\s+name\s*=\s*"([^"]*)"\s*')
_NATIVE_HINT_RE = re.compile(r"<\s*(?:" + _NATIVE_NS + r")?(?:function_calls\s*>|invoke\s+name\s*=)")
# A ``` fenced block up to the next fence or the end of the text (no lazy quantifier before an
# alternative that can match empty: Sonar S6019; same matches).
_FENCED_BLOCK = r"```(?:(?!```).)*(?:```|\Z)"
_FENCED_BLOCK_RE = re.compile(_FENCED_BLOCK, re.DOTALL)
_FENCED_SPLIT_RE = re.compile("(" + _FENCED_BLOCK + ")", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_NATIVE_LINE_HINT_RE = re.compile(r"^[ ]{0,3}" + _NATIVE_HINT_RE.pattern, re.MULTILINE)
_WRAPPERS = ("function_calls", "tool_calls")
_LEADING_BLANK_LINES_RE = re.compile(r"\A(?:[ \t]*\r?\n)+")
_INDENTED_LINE_RE = re.compile(r"^(?: {4}|[ ]{0,3}\t).*$", re.MULTILINE)
_BLANK_LINES_RE = re.compile(r"\n[ \t]*(?:\n[ \t]*){2,}")
_WRAPPER_TAG = r"<\s*/?\s*(?:" + _NATIVE_NS + r")?(?:function_calls|tool_calls)\s*>"
_WRAPPER_LINE_RE = re.compile(r"^ {0,3}" + _WRAPPER_TAG + r"[ \t]*(?:\r?\n|\Z)", re.MULTILINE)
_EMPTY_WRAPPER_RE = re.compile(
    r"<\s*(?:" + _NATIVE_NS + r")?(function_calls|tool_calls)\s*>\s*<\s*/\s*(?:" + _NATIVE_NS
    + r")?\1\s*>[ \t]*")


def code_indent(indent: str) -> bool:
    """Leading whitespace that makes a Markdown indented code block (4+ spaces or a tab)."""
    return "\t" in indent or len(indent) >= 4


def _native_value(raw: str, schema: Any) -> Any:
    """A parameter value: text for a string parameter, else JSON when it parses as an allowed type."""
    types = schema_types(schema) if isinstance(schema, dict) else []
    if types == ["string"]:
        return raw
    try:
        value = json.loads(raw.strip())
    except (ValueError, RecursionError):
        return raw
    if types and not any(type_ok(value, t) for t in types):
        return raw
    return value


def parse_native(text: str, spec: ToolSpec) -> dict[str, Any] | None:
    """The reply's native call markup as an envelope, or None when the reply is not such a call.

    Raises ProtocolError for a duplicate parameter. Names and arguments are checked later by
    validate_envelope, exactly as for an envelope.
    """
    s = _LEADING_BLANK_LINES_RE.sub("", (text or "").rstrip())  # keep the first line's indentation
    start = None
    for m in _NATIVE_TAG_RE.finditer(s):
        if m.group(1) or m.group(2) == "parameter":
            continue
        indent = s[s.rfind("\n", 0, m.start()) + 1:m.start()]
        if not indent.strip() and not code_indent(indent):
            start = m
        break  # the first opening tag decides: inline, or in an indented code block -> prose
    if start is None:
        return None
    prose = s[:start.start()].strip()
    if prose.count("```") % 2:
        return None  # the markup is inside an open code block

    run = _native_run(s, start.start(), spec)
    if run is None:
        return None
    calls, pos = run
    if s[pos:].strip():
        return None  # text after the calls: not the reply's tool part
    envelope: dict[str, Any] = {"tool_calls": calls}
    if prose:
        envelope["content"] = prose
    return envelope


def _tag_at(s: str, p: int) -> re.Match[str] | None:
    """The native tag at ``p`` after optional whitespace, or None."""
    while p < len(s) and s[p].isspace():
        p += 1
    return _NATIVE_TAG_RE.match(s, p)


def _native_run(s: str, begin: int, spec: ToolSpec) -> tuple[list[dict[str, Any]], int] | None:
    """One run of native calls that starts at ``begin`` (an opening wrapper or invoke tag).

    Returns (calls, end) with ``end`` just after the last closing tag, or None when the markup there
    is not a well-formed run. Raises ProtocolError for a duplicate parameter.
    """
    pos = begin
    m = _tag_at(s, pos)
    while m and not m.group(1) and m.group(2) in _WRAPPERS and not m.group(3).strip():
        pos = m.end()
        m = _tag_at(s, pos)
    calls: list[dict[str, Any]] = []
    while m and not m.group(1) and m.group(2) == "invoke":
        invoke = _native_invoke(s, m, spec, len(calls) + 1)
        if invoke is None:
            return None
        call, pos = invoke
        calls.append(call)
        m = _tag_at(s, pos)
    if not calls:
        return None
    while m and m.group(1) and m.group(2) in _WRAPPERS:
        pos = m.end()
        m = _tag_at(s, pos)
    return calls, pos


def _native_invoke(s: str, m: re.Match[str], spec: ToolSpec, number: int) -> tuple[dict[str, Any], int] | None:
    """One invoke element whose opening tag is ``m``: ({"name", "arguments"}, end after its closing tag), or None
    when it is malformed. ``number`` is the call's position, for the duplicate-parameter error."""
    name_m = _NATIVE_NAME_RE.fullmatch(m.group(3))
    if not name_m:
        return None
    name = name_m.group(1)
    params = spec.tools.get(name, {}).get("parameters")
    props = params.get("properties") if isinstance(params, dict) else None
    props = props if isinstance(props, dict) else {}
    args: dict[str, Any] = {}
    pos = m.end()
    while True:
        m = _tag_at(s, pos)
        if m is None:
            return None
        if m.group(1) and m.group(2) == "invoke":
            return {"name": name, "arguments": args}, m.end()
        if m.group(1) or m.group(2) != "parameter":
            return None
        pname_m = _NATIVE_NAME_RE.fullmatch(m.group(3))
        if not pname_m:
            return None
        close = next((c for c in _NATIVE_TAG_RE.finditer(s, m.end())
                      if c.group(1) and c.group(2) == "parameter"), None)
        if close is None:
            return None
        pname = pname_m.group(1)
        if pname in args:
            raise ProtocolError(f"tool call {number}: duplicate parameter {json.dumps(pname[:64])}")
        args[pname] = _native_value(s[m.end():close.start()], props.get(pname))
        pos = close.end()


def _in_inline_code(s: str, index: int) -> bool:
    """True when ``index`` sits after an odd number of backticks on its own line."""
    return s.count("`", s.rfind("\n", 0, index) + 1, index) % 2 == 1


def _collapse_blank_lines(text: str) -> str:
    """Two or more blank lines (they may hold spaces) become one; the ends are trimmed."""
    return _BLANK_LINES_RE.sub("\n\n", text).strip()


def _inline_candidate(s: str, pos: int) -> tuple[re.Match[str], int] | None:
    """The next opening wrapper or invoke tag from ``pos`` that starts a line outside code, with its line start."""
    for m in _NATIVE_TAG_RE.finditer(s, pos):
        if m.group(1) or m.group(2) == "parameter":
            continue
        line_start = s.rfind("\n", 0, m.start()) + 1
        indent = s[line_start:m.start()]
        if (indent.strip() or code_indent(indent) or s[:m.start()].count("```") % 2
                or _in_inline_code(s, m.start())):
            continue
        return m, line_start
    return None


def parse_native_inline(text: str, spec: ToolSpec) -> tuple[dict[str, Any], str] | None:
    """Native call runs anywhere in a reply: prose before, between and after them.

    Each run must start a line outside code (fenced, indented, `inline`) and parse in full. If any
    candidate run is malformed the whole reply is left alone (None): nothing half-valid is passed on
    and no unparsed markup is ever cut out. Returns (envelope, content); content is the reply with
    exactly the consumed runs removed and the blank lines closed up.
    """
    s = _LEADING_BLANK_LINES_RE.sub("", (text or "").rstrip())
    spans: list[tuple[int, int]] = []
    calls: list[dict[str, Any]] = []
    pos = 0
    while True:
        cand = _inline_candidate(s, pos)
        if cand is None:
            break
        run = _native_run(s, cand[0].start(), spec)
        if run is None:
            empty = _EMPTY_WRAPPER_RE.match(s, cand[0].start())
            if empty:  # an empty wrapper is no call; it stays in the text (scrubbed once a call is found)
                pos = empty.end()
                continue
            return None
        run_calls, end = run
        stray = _NATIVE_TAG_RE.match(s, end + (len(s[end:]) - len(s[end:].lstrip())))
        if stray and stray.group(1):
            return None  # a stray closing tag right after the run: a broken call, not a clean one
        calls.extend(run_calls)
        spans.append((cand[1], end))
        pos = end
    if not calls:
        return None
    content = _without_spans(s, spans)
    envelope: dict[str, Any] = {"tool_calls": calls}
    if content:
        envelope["content"] = content
    return envelope, content


def _without_spans(s: str, spans: list[tuple[int, int]]) -> str:
    """``s`` with the consumed runs cut out and the blank lines closed up."""
    parts, last = [], 0
    for a, b in spans:
        parts.append(s[last:a])
        last = b
    parts.append(s[last:])
    return _collapse_blank_lines("\n\n".join(p.strip("\r\n") for p in parts if p.strip()))


def scrub_wrapper_residue(content: str | None) -> str | None:
    """Drop lines that hold only a call wrapper tag (an empty or stray wrapper) outside code fences.

    Run only on the content of a reply whose calls were already taken, so such a wrapper is what is
    left of the consumed markup. Fenced blocks and indented code are never touched.
    """
    if not content or "<" not in content:
        return content
    pieces = _FENCED_SPLIT_RE.split(content)
    cleaned = "".join(
        piece if i % 2 else _WRAPPER_LINE_RE.sub("", _EMPTY_WRAPPER_RE.sub("", piece))
        for i, piece in enumerate(pieces))
    return content if cleaned == content else _collapse_blank_lines(cleaned)


def unquoted(text: str) -> str:
    """The text without ``` fenced blocks, indented code lines and `inline code` spans."""
    return _INLINE_CODE_RE.sub("", _INDENTED_LINE_RE.sub("", _FENCED_BLOCK_RE.sub("", text or "")))


def looks_like_native_call(text: str) -> bool:
    """Native call markup that starts a line, outside code (fenced, indented, `inline`); used when it did not
    parse. A tag merely quoted inside a sentence is prose."""
    return bool(_NATIVE_LINE_HINT_RE.search(unquoted(text)))
