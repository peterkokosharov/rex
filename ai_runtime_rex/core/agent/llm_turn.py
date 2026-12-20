# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""One LLM turn of the agent loop: request, streaming, tool-call deltas, usage (moved out of ``loop.py``, cleanup
plan step 8). ``loop`` re-exports the public names."""

from __future__ import annotations

import json
import queue
import threading
import uuid
from typing import TYPE_CHECKING, Any, Optional

from ..llm import ChatMessage, ToolCall
from .context import ensure_tool_results, estimate_tokens, message_tokens
from .markup import StreamGuard, leaked_tool_call, strip_call_markup
from .tool_calls import _complete_arguments

if TYPE_CHECKING:
    from .loop import AgentLoop, AgentState


MAX_NUDGES = 2
MAX_TRUNCATION_RETRIES = 1
NUDGE_LEAKED = ("Your last reply contained a tool call written as text, so nothing ran. Call the tool through "
                "the tool interface, or, if you have the evidence, give the final answer as plain text.")
NUDGE_EMPTY = ("Your last reply was empty. Continue the task: call the next tool you need, or give the "
               "complete final answer based on the tool results above.")
NUDGE_TRUNCATED_CALL = ("Your last reply was cut off at the output token limit, so its tool call was incomplete and "
                        "did not run. Continue, but keep tool arguments short: write a large file in parts (create "
                        "it with the first part, then add the rest with edits) instead of one huge argument.")
NUDGE_TRUNCATED_TEXT = ("Your last reply was cut off at the output token limit. Continue exactly where it stopped, "
                        "without repeating what you already wrote.")


def truncation_retry(loop: "AgentLoop", response: ChatMessage) -> Optional[str]:
    """A reply cut off at the output token limit: a half-written tool call would fail as "Invalid tool arguments"
    and half an answer would look complete. Say so and ask the model to continue.

    Returns None when the reply was not cut off (or its calls are complete); else the text to keep as the prefix of
    the continuation ("" for a dropped call).
    """
    if getattr(loop, "_last_finish", None) != "length":
        return None
    broken = [tc for tc in response.tool_calls or [] if not _complete_arguments(tc)]
    if not broken and response.tool_calls:
        return None
    loop._note("response truncated at the output token limit; asking the model to continue")
    if response.tool_calls:
        # Drop the unusable calls: no call may stay in the history without a result.
        loop.state.messages[-1] = ChatMessage(role="assistant", content=response.content or "")
        kept, nudge = "", NUDGE_TRUNCATED_CALL
    else:
        kept, nudge = response.content or "", NUDGE_TRUNCATED_TEXT
    loop.state.messages.append(ChatMessage(role="user", content=nudge))
    return kept


def note_unfinished_truncation(loop: "AgentLoop", response: ChatMessage) -> None:
    """The one allowed continuation is used up and the reply was cut off again: say the answer is incomplete."""
    if getattr(loop, "_last_finish", None) == "length" and not response.tool_calls:
        loop._note("output truncated at the output token limit (continuation used up); the answer is incomplete")


def begin_request(loop: "AgentLoop") -> None:
    """Reset what belongs to one request (step budget, interrupt flag, turn counters) and close dangling tool calls."""
    state = loop.state
    state.step, state.current_tool_calls, state.interrupted = 0, [], False
    loop._interrupt_event.clear()
    if loop._cancelled:  # a cancel that came before this request started
        loop.interrupt(announce=False)
    state.turn += 1
    state.turn_tokens_in, state.turn_tokens_out, state.turn_estimated = 0, 0, False
    state.messages = ensure_tool_results(state.messages)


def nudged(loop: "AgentLoop", response: ChatMessage, leaked: bool, ran_tools: bool, nudges: int) -> bool:
    """A tool call written as text, or silence right after tool results, is not an answer: add the nudge message
    (at most ``MAX_NUDGES`` per request) and say True so the loop asks again."""
    if not (leaked or (not response.content and ran_tools)) or nudges >= MAX_NUDGES:
        return False
    loop.state.messages.append(ChatMessage(role="user", content=NUDGE_LEAKED if leaked else NUDGE_EMPTY))
    return True


def show_held_leak(loop: "AgentLoop", response: ChatMessage) -> None:
    """Nudges used up: never lose the text. It was held back while streaming; show it with a warning."""
    loop._note("the model kept writing tool calls as text; showing its reply as it is")
    if getattr(loop, "_held_text", ""):
        held = loop._held_text
        # the part the stream guard held back; raw only when the reply is nothing but a leaked call
        loop.on_token(held if not strip_call_markup(response.content or "") else strip_call_markup(held))


def get_llm_response(loop: "AgentLoop") -> ChatMessage:
    """Stream one reply, show its text through the stream guard, append it to the history and return it.

    Tool offering follows ``loop.policy`` (``AgentPolicy``). By default tools are always offered with
    ``tool_choice="auto"``, like Claude Code: the old keyword heuristic left them off for plain questions and the
    model then wrote fake textual "tool calls" instead of real ones.
    """
    # Auto-compact at 90% of the current model's context window.
    loop._compact_messages()
    loop.state.messages = ensure_tool_results(loop.state.messages)

    policy = loop.policy
    offered = loop.tool_schemas if policy.offer_tools and loop.tool_schemas else None
    # no tool schemas offered (--no-tools, empty tool list, offer_tools off): the plain prompt, never one that
    # describes tools or tells the model to call them
    system = loop.system_prompt if offered else loop.system_prompt_no_tools
    messages = [ChatMessage(role="system", content=system)]
    messages.extend(loop.state.messages)
    def open_stream() -> Any:
        return loop.llm.chat_completion(
            messages=messages,
            tools=offered,
            tool_choice=policy.tool_choice if offered else "none",
            stream=True,
        )

    guard = StreamGuard()
    loop._last_finish = None
    full_content, tool_calls, usage = _read_stream(loop, open_stream, guard)

    rest = guard.finish(False)
    loop._held_text = ""
    if leaked_tool_call(full_content):
        loop._held_text = guard.raw_rest  # never shown as the answer; run() shows it only if the model keeps doing it
    elif rest:
        loop.on_token(rest)  # held markup-looking text that is not a call (JSON answer, XML snippet)

    if tool_calls and not loop.state.interrupted:
        sorted_calls = [tool_calls[i] for i in sorted(tool_calls.keys())]
        for tc in sorted_calls:
            if not tc.id:  # provider sent no id at all; results still need one
                tc.id = f"call_{uuid.uuid4().hex[:24]}"
        msg = ChatMessage(role="assistant", content=full_content, tool_calls=sorted_calls)
    else:
        msg = ChatMessage(role="assistant", content=full_content)

    loop._record_usage(usage, messages, full_content, tool_calls)
    loop.state.messages.append(msg)
    return msg


_POLL_SECONDS = 0.1
_DONE = object()


def _interruptible(loop: "AgentLoop", open_stream: Any) -> Any:
    """Yield the chunks of ``open_stream()`` read on a worker thread. The caller polls, so Ctrl+C (or ``cancel()``)
    takes effect within ~0.1 s even when the endpoint stalls: a blocking socket read is not interrupted by a signal
    on Windows. On a stop request the generator ends and the worker is abandoned (daemon, ends with its socket)."""
    q: queue.Queue[Any] = queue.Queue()

    def work() -> None:
        try:
            for chunk in open_stream():
                q.put(chunk)
            q.put(_DONE)
        except BaseException as exc:  # handed to the reading thread
            q.put(exc)

    threading.Thread(target=work, name="llm-stream", daemon=True).start()
    while True:
        try:
            item = q.get(timeout=_POLL_SECONDS)
        except queue.Empty:
            if loop._interrupt_event.is_set():
                return
            continue
        if item is _DONE:
            return
        if isinstance(item, BaseException):
            raise item
        yield item


def _read_stream(loop: "AgentLoop", open_stream: Any, guard: StreamGuard
                 ) -> tuple[str, dict[int, ToolCall], Optional[dict[str, Any]]]:
    """Consume the chunks: text goes through ``guard`` to ``on_token``, tool-call deltas are merged, the last usage
    numbers and finish reason are kept. A stop request ends the stream and marks the request interrupted."""
    full_content = ""
    tool_calls: dict[int, ToolCall] = {}
    last_index: int | None = None
    usage: dict[str, Any] | None = None
    for chunk in _interruptible(loop, open_stream):
        if loop._interrupt_event.is_set():
            loop.state.interrupted = True
            break

        chunk_usage = getattr(chunk, "usage", None)
        if isinstance(chunk_usage, dict) and chunk_usage:
            usage = chunk_usage

        if chunk.content:
            full_content += chunk.content
            # Lines that start like markup ({ or <) are held until it is clear they are not a tool call
            # written as text: such text must never be shown as the answer.
            out = guard.feed(chunk.content)
            if out:
                loop.on_token(out)

        if chunk.tool_calls:
            for tc_delta in chunk.tool_calls:
                last_index = accumulate_tool_call(tool_calls, tc_delta, last_index)

        if chunk.finish_reason:
            loop._last_finish = chunk.finish_reason
    return full_content, tool_calls, usage


def record_usage(state: "AgentState", usage: Any, messages: list[ChatMessage], full_content: str,
                 tool_calls: dict[int, ToolCall]) -> None:
    """Add one request's token counts to the turn and session totals.

    Providers that send no numbers get a chars/4 estimate, flagged.
    """
    tin = tout = 0
    if isinstance(usage, dict):
        try:
            tin = int(usage.get("prompt_tokens") or 0)
            tout = int(usage.get("completion_tokens") or 0)
        except (TypeError, ValueError):
            tin = tout = 0
    if not tin and not tout:
        state.turn_estimated = True
        tin = sum(message_tokens(m) for m in messages)
        tout = estimate_tokens(full_content) + sum(
            estimate_tokens(json.dumps(tc.function, default=str)) for tc in tool_calls.values())
    state.turn_tokens_in += tin
    state.turn_tokens_out += tout
    state.total_tokens_in += tin
    state.total_tokens_out += tout


def accumulate_tool_call(calls: dict[int, ToolCall], delta: ToolCall, last_index: int | None) -> int:
    """Merge one streamed tool-call delta into ``calls`` (keyed by index).

    OpenAI-style streams send ``index`` on every delta but ``id``, ``type``
    and ``name`` only on the first one; arguments arrive in pieces, and the
    pieces of parallel calls may interleave. A delta without an index (some
    gateways) continues the last call, or starts a new one when it brings a
    new id. Returns the index the delta was merged into.
    """
    index = delta.index
    if index is None:
        if last_index is None or (delta.id and calls[last_index].id and delta.id != calls[last_index].id):
            index = max(calls, default=-1) + 1
        else:
            index = last_index
    tc = calls.get(index)
    if tc is None:
        tc = calls[index] = ToolCall(id="", type="function", function={"name": "", "arguments": ""})
    if delta.id and not tc.id:
        tc.id = delta.id
    if delta.type:
        tc.type = delta.type
    fn = delta.function or {}
    if fn.get("name"):
        tc.function["name"] = fn["name"]
    args = fn.get("arguments")
    if args:
        tc.function["arguments"] += args if isinstance(args, str) else json.dumps(args)
    return index
