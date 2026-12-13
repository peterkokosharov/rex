# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5
# Licensed under MIT License

"""Base tool classes."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


INTERNAL_ARGS = ("_role", "_agent_id")   # the only keys the app adds; every other key is the model's and is shown


_BLANK_LINES_RE = re.compile(r"\n(?:[ \t\r]*\n){3,}")
_BLANKS_RE = re.compile(r"[ \t]{40,}")


def _lines_badge(m: re.Match[str]) -> str:
    return f"\n⟦{m.group(0).count(chr(10)) - 1} blank lines⟧\n"


def _blanks_badge(m: re.Match[str]) -> str:
    run = m.group(0)
    return f"⟦{len(run)} {'spaces' if set(run) == {' '} else 'blanks'}⟧"


def collapse_padding(text: str) -> tuple[str, bool]:
    """``text`` with every run of 3 or more blank lines and of 40 or more spaces / tabs replaced by a visible badge
    (``⟦400 blank lines⟧``, ``⟦15000 spaces⟧``): padding must not push a command out of sight in a scrolling box.
    True when something was replaced."""
    out = _BLANKS_RE.sub(_blanks_badge, _BLANK_LINES_RE.sub(_lines_badge, text))
    return out, out != text


def _clip(text: Any, limit: int = 200) -> str:
    s = str(text)
    return s if len(s) <= limit else s[:limit] + "..."


def _leftovers(args: dict[str, Any], used: set[str]) -> str:
    """The arguments a summary did not show, one ``name=value`` line each (values clipped), so nothing the tool
    receives is invisible in the question (values are shown in full: a card that cuts an argument is Deny-only)."""
    rest = [(k, v) for k, v in args.items() if k not in used]
    if not rest:
        return ""
    lines = "".join(f"\n  {k}={json.dumps(v, ensure_ascii=False, default=str)}" for k, v in rest)
    return "\n\nother arguments:" + lines


def _flat(value: Any) -> str:
    """``value`` as one line: a control character (a newline in a cwd or env value could fake extra lines in the
    question) becomes a visible ``⟦U+XXXX⟧`` badge."""
    return "".join(c if c >= " " and c != "\x7f" else f"⟦U+{ord(c):04X}⟧" for c in str(value))


def default_describe(name: str, args: dict[str, Any]) -> tuple[str, str]:
    """Default (summary, detail) of a call for permission prompts.

    bash shows the command, fileops ``op path`` with the text to write or the
    replacement, other tools their arguments as JSON; for bash and fileops every other
    argument is listed under "other arguments". Only the ``INTERNAL_ARGS`` keys (set by the app) are left out; a model-supplied ``_overwrite`` is shown.
    """
    args = {k: v for k, v in args.items() if k not in INTERNAL_ARGS}
    if name == "bash":
        command = str(args.get("command", ""))
        first = collapse_padding(command.splitlines()[0] if command else "")[0]   # collapse BEFORE the clip: true sizes
        summary = "bash: " + _clip(first, 120)
        detail = command
        cwd = args.get("cwd")
        if cwd not in (None, "", "."):
            summary += f" (cwd: {_clip(_flat(cwd), 60)})"
            detail += f"\n\ncwd: {_flat(cwd)}"
        env = args.get("env")
        if env:
            items = list(env.items()) if isinstance(env, dict) else [("?", env)]
            summary += " (env: " + _clip(", ".join(_flat(k) for k, _ in items), 60) + ")"
            detail += "\n\nenv:" + "".join(f"\n  {_flat(k)}={_flat(v)}" for k, v in items)
        return summary, detail + _leftovers(args, {"command", "cwd", "env"})
    if name == "fileops":
        op = str(args.get("operation") or args.get("op") or "read")
        path = str(args.get("path", ""))
        detail, used = "", {"operation", "op", "path"}
        if "content" in args:
            detail, used = str(args["content"]), used | {"content"}
        elif "old_str" in args or "new_str" in args:
            detail = "--- old\n" + str(args.get("old_str", "")) + "\n+++ new\n" + str(args.get("new_str", ""))
            used |= {"old_str", "new_str"}
        return f"fileops {op} {path}".strip(), detail + _leftovers(args, used)
    try:
        detail = json.dumps(args, indent=2, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        detail = str(args)
    return f"{name}: " + _clip(json.dumps(args, ensure_ascii=False, default=str), 120), detail


@dataclass
class ToolSchema:
    """JSON Schema for tool parameters."""
    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)

    def to_openai(self) -> dict[str, Any]:
        """Convert to OpenAI function calling format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolResult:
    """Result of a tool execution."""
    tool_name: str
    success: bool
    result: Any = None
    error: str | None = None


class Tool(ABC):
    """Base class for all tools."""

    def __init__(self, name: str, description: str, schema: ToolSchema) -> None:
        self.name = name
        self.description = description
        self.schema = schema

    @abstractmethod
    def execute(self, **kwargs: Any) -> Any:
        """Execute the tool with given parameters."""
        pass

    def describe(self, args: dict[str, Any]) -> tuple[str, str]:
        """(summary, detail) shown when the call needs permission. Override for a better preview."""
        return default_describe(self.name, args)

    def to_openai(self) -> dict[str, Any]:
        return self.schema.to_openai()