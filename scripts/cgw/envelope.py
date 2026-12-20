# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""The JSON envelope the model answers with in tool mode: {"tool_calls":[{"name","arguments"}]} or
{"content": ...}. ``parse_envelope`` reads it strictly, ``validate_envelope`` checks it against the request's tools.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .errors import ProtocolError
from .request import ToolSpec
from .schema import check_args, coerce_integers

MAX_ARGS_BYTES = 256 * 1024
MAX_CALLS = 16
# One surrounding ```json fence. The body is only ever used stripped, so the greedy group (no lazy group next to
# optional whitespace: Sonar S8786) gives the same result.
FENCE_RE = re.compile(r"\A```(?:json)?[ \t]*\r?\n(.*)```\Z", re.DOTALL | re.IGNORECASE)

_CALL_TYPES = ("function", "tool_use", "tool_call", "function_call")
_CALL_WRAPPERS = ("function", "function_call", "tool_call", "tool_use", "invoke")
_ARG_KEYS = ("arguments", "parameters", "input", "args", "tool_input")
_TOOL_NAME_KEYS = ("name", "tool", "tool_name", "function")
_CALL_KEYS = frozenset({"name", "arguments", "id", "type"})


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ProtocolError(f"duplicate key {json.dumps(key[:64])} in the JSON reply")
        out[key] = value
    return out


def _unfenced(text: str) -> str:
    """The stripped reply with one surrounding ```json fence removed."""
    s = (text or "").strip()
    fenced = FENCE_RE.match(s)
    return fenced.group(1).strip() if fenced else s


def parse_envelope(text: str) -> dict[str, Any] | None:
    """Parse a reply as the JSON envelope; None when it is prose (does not start with '{').

    One surrounding ```json fence is removed first. Only whitespace may follow the object. Prose
    before the first '{' is never searched for JSON. Raises ProtocolError for a broken envelope.
    """
    s = _unfenced(text)
    if not s.startswith("{"):
        return None
    try:
        obj, end = json.JSONDecoder(object_pairs_hook=_no_duplicate_keys).raw_decode(s)
    except (ValueError, RecursionError):
        raise ProtocolError("the reply is not valid JSON") from None
    if s[end:].strip():
        raise ProtocolError("text after the JSON object")
    if not isinstance(obj, dict):
        raise ProtocolError("the reply must be a JSON object")
    unknown = sorted(set(obj) - {"content", "tool_calls"})
    if unknown:
        raise ProtocolError(f"unknown key {json.dumps(unknown[0][:64])}; use only content and tool_calls")
    return obj


def is_bare_json_answer(text: str, spec: ToolSpec) -> bool:
    """A reply that is one JSON object with neither "content" nor "tool_calls" and that does not look like a
    bare call ({"name": <tool>, ...} or {"name": ..., "arguments": ...}): the model's final answer happens
    to be JSON. Only used under tool_choice auto."""
    s = _unfenced(text)
    if not s.startswith("{"):
        return False
    try:
        obj, end = json.JSONDecoder().raw_decode(s)
    except (ValueError, RecursionError):
        return False
    if s[end:].strip() or not isinstance(obj, dict) or not obj:
        return False
    if "content" in obj or "tool_calls" in obj:
        return False
    return not _call_shaped(obj, spec)


def _call_shaped(obj: Any, spec: ToolSpec) -> bool:
    """A JSON object that looks like a tool call in some other format (OpenAI function, Anthropic tool_use,
    {"tool": ..., "input": ...}, or names one of the tools, ignoring case): a malformed call, not an answer.

    Plain data that merely has a key such as "input" or "tool" is still an answer: a call needs a call type,
    a wrapper object, "arguments"/"parameters", a known tool name, or a name key together with an argument key.
    """
    if not isinstance(obj, dict):
        return False
    keys = {str(k).lower(): v for k, v in obj.items()}
    if str(keys.get("type", "")).lower() in _CALL_TYPES:
        return True
    if any(isinstance(keys.get(k), dict) for k in _CALL_WRAPPERS):
        return True
    if "arguments" in keys or "parameters" in keys:
        return True
    tools = {t.lower() for t in spec.tools}
    names = [keys[k] for k in _TOOL_NAME_KEYS if isinstance(keys.get(k), str)]
    if any(n.lower() in tools for n in names):
        return True
    return bool(names) and any(k in keys for k in _ARG_KEYS)


def _normalise_call(call: dict[str, Any], i: int) -> dict[str, Any]:
    """Repair two harmless shapes without a retry; everything is still validated afterwards.

    * the OpenAI shape {"id", "type", "function": {"name", "arguments"}} -> {"name", "arguments"}
    * arguments given as a JSON string that holds an object -> that object
    """
    if "function" in call and "name" not in call and isinstance(call["function"], dict):
        fn = call["function"]
        if set(call) - {"function", "id", "type"} or set(fn) - {"name", "arguments"}:
            raise ProtocolError(f"tool call {i}: unknown keys; use only name and arguments")
        call = {"name": fn.get("name"), "arguments": fn.get("arguments", {})}
    args = call.get("arguments")
    if isinstance(args, str):
        try:
            parsed = json.loads(args) if args.strip() else {}
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, dict):
            call = {**call, "arguments": parsed}
    return call


def validate_envelope(envelope: dict[str, Any], spec: ToolSpec) -> tuple[str | None, list[tuple[str, dict]]]:
    """Check an envelope against the request's tools; return (content, [(name, arguments)]).

    Raises ProtocolError on the first problem: a half-valid set of calls is never passed on.
    """
    content = envelope.get("content")
    if content is not None and not isinstance(content, str):
        raise ProtocolError("'content' must be a string")
    raw_calls = envelope.get("tool_calls")
    if raw_calls is None:
        raw_calls = []
    if not isinstance(raw_calls, list):
        raise ProtocolError("'tool_calls' must be a list")
    if len(raw_calls) > MAX_CALLS:
        raise ProtocolError(f"too many tool calls ({len(raw_calls)}; at most {MAX_CALLS})")
    if not spec.parallel and len(raw_calls) > 1:
        raise ProtocolError("only one tool call is allowed per reply")
    calls = [_validate_call(call, i, spec) for i, call in enumerate(raw_calls, 1)]
    if not calls and not (content or "").strip():
        raise ProtocolError("empty reply: give tool_calls or content")
    if spec.choice in ("required", "forced") and not calls:
        raise ProtocolError("this reply must call a tool")
    return content, calls


def _validate_call(call: Any, i: int, spec: ToolSpec) -> tuple[str, dict]:
    """Call number ``i`` of an envelope as (name, arguments); raises ProtocolError for the first problem."""
    if not isinstance(call, dict):
        raise ProtocolError(f"tool call {i} must be an object")
    call = _normalise_call(call, i)
    extra = sorted(set(call) - _CALL_KEYS)
    if extra:
        raise ProtocolError(f"tool call {i}: unknown key {json.dumps(extra[0][:64])}; "
                            "use only name and arguments")
    name = call.get("name")
    if not isinstance(name, str) or not name:
        raise ProtocolError(f"tool call {i} has no 'name'")
    if name not in spec.tools:
        raise ProtocolError(f"tool call {i}: unknown tool {json.dumps(name[:64])}")
    if spec.forced and name != spec.forced:
        raise ProtocolError(f"tool call {i}: only the tool {spec.forced} may be called")
    args = call.get("arguments", {})
    if not isinstance(args, dict):
        raise ProtocolError(f"tool call {i} ({name}): 'arguments' must be a JSON object")
    if len(json.dumps(args, ensure_ascii=False).encode("utf-8")) > MAX_ARGS_BYTES:
        raise ProtocolError(f"tool call {i} ({name}): arguments larger than {MAX_ARGS_BYTES // 1024} KB")
    problem = check_args(args, spec.tools[name]["parameters"])
    if problem:
        raise ProtocolError(f"tool call {i} ({name}): {problem}")
    return name, coerce_integers(args, spec.tools[name]["parameters"])
