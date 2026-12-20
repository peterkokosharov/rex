# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""Request parsing: model names, message text, and the tools / tool_choice of a request (``tool_spec``)."""

from __future__ import annotations

import json
import re
from typing import Any

from .errors import INVALID_REQUEST, GatewayError, bad_request

ALIASES = ("haiku", "sonnet", "opus")
MAX_TOOLS = 64
MAX_TOOL_SCHEMA_BYTES = 16 * 1024
_MODEL_RE = re.compile(r"claude-[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\[[A-Za-z0-9]+\])?")
_TOOL_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def valid_model(name: str) -> bool:
    """Accept CLI aliases and full ids like claude-sonnet-4-6 (or claude-sonnet-4-5[1m]).

    After "claude-" a letter or digit must follow; no "..", no trailing '.' or '-', brackets only as a suffix.
    """
    if name in ALIASES:
        return True
    return isinstance(name, str) and bool(_MODEL_RE.fullmatch(name)) and ".." not in name


def content_text(content: Any) -> str:
    """Return plain text from an OpenAI message content (string or parts list)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(parts)
    return str(content)


class ToolSpec:
    """Tools and tool_choice of one request (see tool_spec).

    ``tools`` maps name -> {"description", "parameters"}; ``choice`` is auto, required or forced.
    """

    def __init__(self, tools: dict[str, dict[str, Any]], choice: str = "auto", forced: str | None = None,
                 parallel: bool = True) -> None:
        self.tools = tools
        self.choice = choice
        self.forced = forced
        self.parallel = parallel


def tool_spec(req: dict[str, Any]) -> ToolSpec | None:
    """Tool mode settings of a request, or None for the plain chat path.

    Tool mode is on when ``tools`` is a non-empty list and ``tool_choice`` is not "none".
    Raises GatewayError (400/413) for malformed tools, tool_choice or a cap overrun.
    """
    tools = req.get("tools")
    if tools is None:
        return None
    if not isinstance(tools, list):
        raise bad_request("'tools' must be a list")
    choice = req.get("tool_choice")
    if not tools or choice == "none":
        return None
    if len(tools) > MAX_TOOLS:
        raise bad_request(f"too many tools ({len(tools)}; at most {MAX_TOOLS})")
    parsed: dict[str, dict[str, Any]] = {}
    for tool in tools:
        name, entry = _parse_tool(tool, parsed)
        parsed[name] = entry
    spec = ToolSpec(parsed, parallel=req.get("parallel_tool_calls") is not False)
    spec.choice, spec.forced = _parse_choice(choice, parsed)
    return spec


def _parse_tool(tool: Any, parsed: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """One entry of ``tools`` as (name, {"description", "parameters"}); ``parsed`` holds the names seen so far."""
    fn = tool.get("function") if isinstance(tool, dict) else None
    if not isinstance(fn, dict) or tool.get("type", "function") != "function":
        raise bad_request("each tool must be {\"type\":\"function\",\"function\":{...}}")
    name = fn.get("name")
    if not isinstance(name, str) or not _TOOL_NAME_RE.fullmatch(name):
        raise bad_request("tool names must be 1-128 characters of A-Z a-z 0-9 _ . -")
    if name in parsed:
        raise bad_request(f"duplicate tool name '{name}'")
    if len(json.dumps(fn, ensure_ascii=False).encode("utf-8")) > MAX_TOOL_SCHEMA_BYTES:
        raise GatewayError(413, f"tool '{name}' is larger than {MAX_TOOL_SCHEMA_BYTES // 1024} KB",
                           INVALID_REQUEST)
    params = fn.get("parameters")
    if params is None:
        params = {"type": "object", "properties": {}}
    if not isinstance(params, dict):
        raise bad_request(f"tool '{name}': 'parameters' must be an object")
    desc = fn.get("description")
    return name, {"description": desc if isinstance(desc, str) else "", "parameters": params}


def _parse_choice(choice: Any, parsed: dict[str, dict[str, Any]]) -> tuple[str, str | None]:
    """``tool_choice`` (not "none") as (auto | required | forced, the forced tool name or None)."""
    if choice is None or choice == "auto":
        return "auto", None
    if choice == "required":
        return "required", None
    if isinstance(choice, dict) and choice.get("type") == "function" \
            and isinstance(choice.get("function"), dict) and isinstance(choice["function"].get("name"), str):
        forced = choice["function"]["name"]
        if forced not in parsed:
            raise bad_request(f"tool_choice names an unknown tool '{forced[:64]}'")
        return "forced", forced
    raise bad_request("tool_choice must be \"none\", \"auto\", \"required\" or "
                      "{\"type\":\"function\",\"function\":{\"name\":...}}")
