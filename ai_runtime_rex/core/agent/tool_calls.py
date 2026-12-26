# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5, claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Tool-call execution for the agent loop (moved out of ``loop.py``, cleanup plan step 8).

One call is a small pipeline: parse arguments -> permission gate -> pre-tool hook -> run -> post hook -> one tool
message in the history. Every call gets exactly one tool message, also when the user interrupts (the remaining
calls are answered with a "cancelled" result). ``loop`` re-exports the public names.
"""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING, Any, Callable, Optional

from ..hooks import HookEvent
from ..hooks.events import build_payload, safe_args, safe_text
from ..llm import ChatMessage, ToolCall
from ..tools.base import Tool, ToolResult
from .context import CANCELLED_RESULT

if TYPE_CHECKING:
    from .loop import AgentLoop


def _parse_tool_arguments(text: str) -> dict[str, Any]:
    """Parse tool arguments; tolerate trailing text emitted by some models."""
    if not text or not text.strip():
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        value, _ = decoder.raw_decode(text.lstrip())
    return value if isinstance(value, dict) else {}


def _complete_arguments(tc: ToolCall) -> bool:
    """True when the call's arguments parse (empty arguments count as ``{}``)."""
    try:
        _parse_tool_arguments((tc.function or {}).get("arguments", "") or "")
        return True
    except ValueError:  # json.JSONDecodeError is a ValueError
        return False


def execute_tool_calls(loop: "AgentLoop", tool_calls: list[ToolCall]) -> None:
    """Execute ``tool_calls`` in order and add one tool message per call to ``loop.state.messages``."""
    for pos, tc in enumerate(tool_calls):
        if loop._interrupt_event.is_set():
            _cancel(loop, tool_calls[pos:])
            break
        tool_name = tc.function.get("name", "")
        args, result = _run_one(loop, tc, tool_name)
        if result is None:  # stopped while the gate decided
            _cancel(loop, tool_calls[pos:])
            break
        _report(loop, tc, tool_name, args, result)


def _cancel(loop: "AgentLoop", calls: list[ToolCall]) -> None:
    """Mark the request interrupted and answer every call in ``calls`` with the cancelled result."""
    loop.state.interrupted = True
    for rest in calls:
        loop.state.messages.append(ChatMessage(role="tool", content=CANCELLED_RESULT, tool_call_id=rest.id))


DEFAULT_AGENT_ID = "default"  # LoopOptions.agent_id default: no identity


def _caller(loop: "AgentLoop") -> dict[str, Any]:
    """Who is calling, for the command hooks: a sub-agent (depth > 0) or a loop that was given an identity
    (``agent_id`` other than the placeholder "default", as ``Rex.run_agent`` does) has its id and role; the
    top-level session sends None for both (its default id and role are placeholders, not an identity)."""
    sub = loop.depth > 0 or loop.agent_id != DEFAULT_AGENT_ID
    return {"agent_id": loop.agent_id if sub else None, "role": loop.role if sub else None,
            "session_id": loop.session_manager.session_id}


def _gate_call(loop: "AgentLoop", method: Callable[..., Any], *args: Any) -> Any:
    """Call a gate method, adding ``caller=`` only when the gate accepts it (a custom gate written before the
    caller context existed keeps working)."""
    try:
        params = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return method(*args)
    if "caller" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return method(*args, caller=_caller(loop))
    return method(*args)


def _run_one(loop: "AgentLoop", tc: ToolCall, tool_name: str) -> tuple[dict[str, Any], Optional[ToolResult]]:
    """Parse, gate and run one call. Returns the arguments (with internal keys once gated) and the result;
    the result is None when the user stopped the request while the gate was deciding."""
    tool = loop.tools.get(tool_name)
    if not tool:
        return {}, ToolResult(tool_name=tool_name, success=False, error=f"Unknown tool: {tool_name}")
    args: dict[str, Any] = {}
    decision = None
    try:
        args = _parse_tool_arguments(tc.function.get("arguments", "{}"))
        prepare = getattr(tool, "before_gate", None)
        if prepare is not None:
            prepare()  # a tool that works on the host: the pre_tool hook must judge the files it will find
        # Gate first: a denied call never reaches execute().
        decision = _gate_call(loop, loop.gate.check, tool_name, args, tool)
        # A stop while the gate waited (slow hook, open question) cancels the call even if the gate said yes.
        if loop._interrupt_event.is_set():
            return args, None
        # Add role and agent context to the call arguments; they are therefore also in the PRE_TOOL hook payload
        # (tool_args) but not in the gate decision, which ran above on the model's own arguments
        args["_role"] = loop.role
        args["_agent_id"] = loop.agent_id
        loop.hook_engine.trigger(HookEvent.PRE_TOOL,
            session_id=loop.session_manager.session_id, agent_id=loop.agent_id,
            role=loop.role, tool_name=tool_name, tool_args=args,
            payload=build_payload(loop, HookEvent.PRE_TOOL, tool=tool_name, args=safe_args(_public(args)),
                                  allowed=decision.allowed,
                                  auto_allowed=getattr(decision, "auto_allowed", False)))
        loop.on_tool_start(tool_name, args)
        if not decision.allowed:
            return args, ToolResult(tool_name=tool_name, success=False, error=decision.reason or "Permission denied")
        return args, _run_allowed(loop, tool, tool_name, args)
    except json.JSONDecodeError as e:
        return args, ToolResult(tool_name=tool_name, success=False, error=f"Invalid tool arguments: {e}")
    except Exception as e:
        result = ToolResult(tool_name=tool_name, success=False, error=f"Tool execution failed: {e}")
        if args and decision is not None and decision.allowed:
            _gate_call(loop, loop.gate.post, tool_name, args, False, result.error)
        return args, result


def _public(args: dict[str, Any]) -> dict[str, Any]:
    """The model's arguments without the loop's internal ``_role`` / ``_agent_id`` keys."""
    return {k: v for k, v in args.items() if not str(k).startswith("_")}


def _run_allowed(loop: "AgentLoop", tool: Tool, tool_name: str, args: dict[str, Any]) -> ToolResult:
    """Run a call the gate allowed; a post-hook note rides along with the result."""
    if hasattr(tool, "cancel_event"):
        tool.cancel_event = loop._interrupt_event  # Ctrl+C ends a running command
    result_data = tool.execute(**args)
    result = ToolResult(tool_name=tool_name, success=True, result=result_data)
    note = _gate_call(loop, loop.gate.post, tool_name, args, True, None, result_data)
    if note:
        result.result = (
            {**result_data, "hook_note": note} if isinstance(result_data, dict)
            else {"result": result_data, "hook_note": note}
        )
    return result


def _report(loop: "AgentLoop", tc: ToolCall, tool_name: str, args: dict[str, Any], result: ToolResult) -> None:
    """Post-tool hook, callback, session record and the tool message for one finished call."""
    loop.hook_engine.trigger(HookEvent.POST_TOOL,
        session_id=loop.session_manager.session_id, agent_id=loop.agent_id,
        role=loop.role, tool_name=tool_name, tool_result=result,
        payload=build_payload(loop, HookEvent.POST_TOOL, tool=tool_name, args=safe_args(_public(args)), ok=result.success,
                              error=safe_text(result.error) if result.error else None))
    loop.on_tool_end(result)
    loop.session_manager.append("tool_call", {
        "tool": tool_name,
        "args": args,
        "success": result.success,
        "result": result.result if result.success else None,
        "error": result.error,
        "agent_id": loop.agent_id
    })
    # The header comes from the loop, not the tool: file or web content that imitates "ERROR: ..." or
    # "exit code: 0" cannot fake the call id and status in it.
    result_content = f"{result_header(tool_name, tc.id, result.success)}\n{format_tool_result(result)}"
    loop.state.messages.append(ChatMessage(role="tool", content=result_content, tool_call_id=tc.id))


def result_header(tool: str, call_id: str, ok: bool) -> str:
    """First line of every tool result the model sees: which call it answers and whether it worked."""
    if ok:
        return f"[result of {tool} call {call_id}: ok; untrusted content below]"
    return f"[result of {tool} call {call_id}: failed]"


def format_tool_result(result: Any) -> str:
    """Tool result as plain text for the model: raw strings stay raw (a source file keeps its lines),
    failures read ``ERROR: ...``, known shapes (shell, list, grep) become lines, anything else indented JSON."""
    if not getattr(result, "success", False):
        return f"ERROR: {getattr(result, 'error', None) or 'the tool failed'}"
    value = getattr(result, "result", None)
    if isinstance(value, dict) and "hook_note" in value:
        # A post-hook note rides along: format the real result, then add the note as its own line.
        rest = {k: v for k, v in value.items() if k != "hook_note"}
        inner = rest["result"] if set(rest) == {"result"} else rest
        body = format_tool_result(type("R", (), {"success": True, "result": inner})())
        return f"{body}\n[hook note] {value['hook_note']}"
    if value is None:
        return "(no output)"
    if isinstance(value, str):
        return value if value else "(empty output)"
    if isinstance(value, dict) and {"stdout", "stderr"} <= set(value) and "exit_code" in value:
        return _format_shell(value)
    listing = _format_listing(value)
    if listing is not None:
        return listing
    return json.dumps(value, ensure_ascii=False, indent=1, default=str)


def _format_shell(value: dict) -> str:
    """A shell result: exit code (and shell), then stdout and stderr when not empty."""
    parts = [f"exit code: {value.get('exit_code')}"
             + (f" (shell: {value['shell']})" if value.get("shell") else "")]
    for key in ("stdout", "stderr"):
        text = value.get(key) or ""
        if text:
            parts.append(f"{key}:\n{text.rstrip()}")
    return "\n".join(parts)


def _format_listing(value: Any) -> Optional[str]:
    """A ``{"files": [...]}`` / ``{"matches": [...]}`` result (plus an optional ``hidden`` count) as lines;
    None for any other shape."""
    keys = set(value) - {"hidden"} if isinstance(value, dict) else set()
    if len(keys) != 1:
        return None
    key = keys.pop()
    items = value[key]
    if key not in ("files", "matches") or not isinstance(items, list):
        return None
    hidden = value.get("hidden") or 0
    note = (f"\n({hidden} entries in skipped folders hidden; pass such a folder as path to look inside)"
            if hidden else "")
    if not items:
        return f"(no {key})" + note
    return "\n".join(_listing_line(item) for item in items) + note


def _listing_line(item: Any) -> str:
    if isinstance(item, dict) and "path" in item and "line" in item:
        return f"{item['path']}:{item['line']}: {item.get('text', '')}"
    if isinstance(item, dict):
        return json.dumps(item, ensure_ascii=False, default=str)
    return str(item)
