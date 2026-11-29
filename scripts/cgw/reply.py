# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""One CLI reply in tool mode -> (content, calls): the envelope, Claude's native markup, a salvaged trailing
envelope, or plain content (``interpret_reply``); plus the checks for a call the model tried but did not write
readably."""

from __future__ import annotations

import json
import re
from typing import Any

from .envelope import is_bare_json_answer, parse_envelope, validate_envelope
from .errors import ProtocolError
from .native import code_indent, looks_like_native_call, parse_native, parse_native_inline, scrub_wrapper_residue, \
    unquoted
from .request import ToolSpec

_TOOL_CALLS_KEY_RE = re.compile(r'"tool_calls"\s*:')
_LINE_BRACE_RE = re.compile(r"^[ \t]*(\{)", re.MULTILINE)
# An envelope written inside prose ("I'll read it: {"tool_calls": ...}"). It is never extracted (text
# before the first '{' is not searched for calls); the model is asked once for a clean envelope.
_EMBEDDED_ENVELOPE_RE = re.compile(r'\{\s*"tool_calls"\s*:')


def has_embedded_envelope(text: str) -> bool:
    """An envelope written into prose: '{"tool_calls":' that starts a line, or a complete envelope object
    (it parses and holds a tool_calls list) inside a sentence. A sentence that only quotes the key is prose."""
    s = unquoted(text)
    for m in _EMBEDDED_ENVELOPE_RE.finditer(s):
        if not s[s.rfind("\n", 0, m.start()) + 1:m.start()].strip():
            return True
        try:
            obj, _ = json.JSONDecoder().raw_decode(s, m.start())
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("tool_calls"), list):
            return True
    return False


def looks_like_attempted_call(text: str) -> bool:
    """Unparsed native markup or an envelope inside prose: the model tried to call a tool."""
    return looks_like_native_call(text) or has_embedded_envelope(text)


def _trailing_envelope_text(s: str, key_at: int) -> tuple[int, str] | None:
    """(start, body) of the one envelope that ends the reply: a closing ```json fence, or a '{' that starts a
    line before the "tool_calls" key at ``key_at``; None when there is neither."""
    if s.endswith("```"):
        close = len(s) - 3
        open_ = s.rfind("```", 0, close)
        header_end = s.find("\n", open_) if open_ >= 0 else -1
        if header_end < 0 or header_end > close or s[open_ + 3:header_end].strip().lower() not in ("", "json"):
            return None
        return open_, s[header_end + 1:close]
    braces = [m.start(1) for m in _LINE_BRACE_RE.finditer(s, 0, key_at)]
    if not braces:
        return None
    return braces[-1], s[braces[-1]:]


def salvage_envelope(text: str) -> dict[str, Any] | None:
    """A single valid-looking envelope that ends the reply, fenced or bare, with prose before it.

    Seen 2026-11-28: a broken native stub followed by a correct envelope in a ```json block. The
    envelope must be the only one in the reply, start on its own line (an opening fence or the '{'
    itself, not in an indented or open code block), parse strictly (parse_envelope) and hold tool
    calls; nothing may follow it. The prose before it becomes the content unless it is itself call
    markup. The result still goes through validate_envelope.
    """
    s = (text or "").rstrip()
    keys = list(_TOOL_CALLS_KEY_RE.finditer(s))
    if len(keys) != 1:
        return None
    found = _trailing_envelope_text(s, keys[0].start())
    if found is None:
        return None
    start, body = found
    indent = s[s.rfind("\n", 0, start) + 1:start]
    prose = s[:start]
    if indent.strip() or code_indent(indent) or prose.count("```") % 2:
        return None
    try:
        envelope = parse_envelope(body)
    except ProtocolError:
        return None
    if not envelope or not envelope.get("tool_calls"):
        return None
    prose = prose.strip()
    if not envelope.get("content") and prose and not looks_like_native_call(prose):
        envelope = {**envelope, "content": prose}
    return envelope


def interpret_reply(result: dict[str, Any], spec: ToolSpec,
                    info: dict[str, Any] | None = None) -> tuple[str | None, list[tuple[str, dict]]]:
    """(content, calls) from one CLI result in tool mode; raises ProtocolError for a bad reply.

    A reply that does not start with '{' is checked for Claude's native call markup (parse_native),
    then validated like an envelope; otherwise it is plain content, accepted only under tool_choice
    auto. ``info["form"]`` is set to "envelope", "native" or "text".
    """
    info = {} if info is None else info
    content, calls = _interpret_reply(result, spec, info)
    if calls:
        content = scrub_wrapper_residue(content)
    return content, calls


def _interpret_reply(result: dict[str, Any], spec: ToolSpec,
                     info: dict[str, Any]) -> tuple[str | None, list[tuple[str, dict]]]:
    text = str(result.get("text") or "")
    structured = result.get("structured")
    if isinstance(structured, dict):  # --json-schema result: already an object
        envelope = parse_envelope(json.dumps(structured))
    else:
        if spec.choice == "auto" and is_bare_json_answer(text, spec):
            info["form"] = "text"
            return text, []
        envelope = parse_envelope(text)
    info["form"] = "envelope"
    if envelope is None:
        envelope = parse_native(text, spec)
        if envelope is not None:
            info["form"] = "native"
            return validate_envelope(envelope, spec)
        envelope = salvage_envelope(text)
        if envelope is not None:
            info["form"] = "salvaged"
            return validate_envelope(envelope, spec)
        inline = parse_native_inline(text, spec)
        if inline is not None:
            info["form"] = "native"
            return validate_envelope(inline[0], spec)
        info["form"] = "text"
        if not text.strip():
            raise ProtocolError("empty reply: give tool_calls or content")
        if spec.choice != "auto":
            raise ProtocolError("the reply must be the JSON envelope with a tool call")
        return text, []
    return validate_envelope(envelope, spec)
