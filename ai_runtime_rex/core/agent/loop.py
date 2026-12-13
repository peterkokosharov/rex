# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Agent loop - ReAct pattern with streaming and tool execution."""

from __future__ import annotations

import atexit
import sys
import threading
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..config import Config
from ..llm import LiteLLMClient, ChatMessage, ChatCompletionChunk, ToolCall
from ..tools import FileOpsTool, BashTool, GitTool, DiagramTool, WebSearchTool
from ..tools.edit import EditTool, ReadTracker
from ..tools.mcp_tool import load_mcp_tools
from ..permissions.rules import ALLOW, parse_rule
from ..tools.webfetch import WebFetchTool
from ..tools.skills import LoadSkillTool, ReadSkillFileTool
from ..skills import discover_skills
from ..trust import trust_workspace
from .instructions import Instructions, load_instructions
from ..profiles import Profile, build_profile
from ..tools.base import Tool, ToolResult
from ..guard import get_guard_client
from ..guard.copyhooks import turn_end
from ..session import SessionManager, create_session_manager
from ..hooks import HookEngine, HookEvent, get_hook_engine
from ..agent.state import CheckpointManager
from .gate import Asker, PermissionGate, reject_bash_allow
from .policy import AgentPolicy, LoopOptions, resolve_policy, truthy as _truthy
from .context import compact_messages, context_tokens, ensure_tool_results
from .context_status import ContextStatusMixin
from .prompt import build_system_prompt, shell_line
from .sigint import sigint_scope
# The code below moved out of this module in cleanup step 8; the names stay importable from here.
from .llm_turn import (  # noqa: F401
    MAX_NUDGES, MAX_TRUNCATION_RETRIES, NUDGE_EMPTY, NUDGE_LEAKED, NUDGE_TRUNCATED_CALL, NUDGE_TRUNCATED_TEXT,
    accumulate_tool_call, get_llm_response, note_unfinished_truncation, record_usage, show_held_leak, truncation_retry,
)
from .markup import MarkupFilter, StreamGuard, leaked_tool_call, strip_call_markup  # noqa: F401
from .tool_calls import (  # noqa: F401
    _complete_arguments, _parse_tool_arguments, execute_tool_calls, format_tool_result, result_header,
)


@dataclass
class AgentState:
    """Current state of the agent.

    ``messages`` is the shared conversation context and survives every call to
    ``AgentLoop.run()``. ``step`` and ``interrupted`` are per-request and are
    reset at the start of each run; ``turn`` counts requests in this context.
    """
    messages: list[ChatMessage] = field(default_factory=list)
    step: int = 0
    max_steps: int = 20
    current_tool_calls: list[ToolCall] = field(default_factory=list)
    interrupted: bool = False
    turn: int = 0
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    total_cost: float = 0.0
    turn_tokens_in: int = 0
    turn_tokens_out: int = 0
    turn_estimated: bool = False


class AgentLoop(ContextStatusMixin):
    """Main ReAct agent loop."""

    profile: Optional[Profile] = None

    def __init__(
        self,
        config: Config,
        llm_client: Optional[LiteLLMClient] = None,
        tools: Optional[list[Tool]] = None,
        *,
        policy: Optional[AgentPolicy] = None,
        options: Optional[LoopOptions] = None,
        **flat: Any,
    ) -> None:
        """``policy``: step budget and tool offering (default ``AgentPolicy.from_config(config)``: 60 steps, tools
        always offered). ``options``: callbacks, services and identity (``LoopOptions``). The flat keywords of the
        ``LoopOptions`` fields (``on_token=``, ``asker=``, ``role=`` ...) override ``options``; ``tool_names=``
        sets the policy's tool allowlist. ``tools`` (Tool objects) replaces the default tool set."""
        self.config = config
        self.policy, opts = resolve_policy(config, policy, options, flat)
        # Per-instance state (never class attributes: two agents in one process must not share it).
        self._instructions = Instructions()
        self.instruction_paths: list = []
        # Embedders pass quiet=True (no stderr notes) and install_signal_handler=False (host owns Ctrl+C);
        # with on_notice the notes go there instead of stderr (TUI plan E3).
        self._quiet = opts.quiet
        self._on_notice = opts.on_notice
        # Own read tracker per loop, shared by edit and fileops: a read in one agent
        # must not unlock an edit in another.
        self.read_tracker = ReadTracker() if opts.read_tracker is None else opts.read_tracker
        self.llm = llm_client or LiteLLMClient.from_config(config)
        self.state = AgentState()
        self.state.max_steps = self.policy.max_steps  # the step budget comes from the policy
        self.on_token = opts.on_token or (lambda t: None)
        self.on_tool_start = opts.on_tool_start or (lambda n, a: None)
        self.on_tool_end = opts.on_tool_end or (lambda r: None)
        self.on_thinking = opts.on_thinking or (lambda t: None)
        self.on_context = opts.on_context or (lambda c: None)
        self._ctx_warned = False
        self._held_text = ""  # llm_turn: the part of a streamed reply the stream guard held back
        self._last_finish: Optional[str] = None  # llm_turn: finish_reason of the last streamed chunk

        self.tools: dict[str, Tool] = {}
        self._mcp_manager: Any = None
        if tools:
            for tool in tools:
                self.tools[tool.name] = tool
        else:
            names = self.policy.tool_names
            self._init_default_tools(None if names is None else list(names))
        self.tool_schemas = [t.to_openai() for t in self.tools.values()]
        self._rebuild_prompts()  # system prompts with and without tools

        self.session_manager = opts.session_manager or create_session_manager()
        self.hook_engine = opts.hook_engine or get_hook_engine()
        self.checkpoint_manager = opts.checkpoint_manager
        # Permission gate: rules + hook commands + asker. Without an asker every
        # "ask" is denied (one-shot, no UI); P4 passes the REPL/JSONL asker.
        # permissions.persist=false (env-only CLI mode): "allow always" lasts for the session, nothing is written
        # to ~/.config; permissions.store_file (AI_REX_PERMISSIONS_FILE) keeps those rules in one named file.
        self._setup_gate(config, opts.gate, opts.asker)
        self.agent_id, self.role, self.depth = opts.agent_id, opts.role, opts.depth
        self._start(opts.install_signal_handler)

    def _start(self, install_signal_handler: bool) -> None:
        """Interrupt handling and the start hooks. Ctrl+C and SESSION_START belong to the top-level agent only:
        a sub-agent (depth > 0) must not take Ctrl+C from its parent, and signal.signal() raises ValueError off
        the main thread."""
        self._interrupt_event = threading.Event()
        self._cancelled = False  # sticky: see cancel()
        top_level = self.depth == 0
        # The handler is installed only around run() (see sigint.py): between requests Ctrl+C keeps its
        # default meaning at the prompt and for "!" commands.
        self._owns_sigint = bool(install_signal_handler and top_level)
        self._sigint_count = 0

        if top_level:
            self.hook_engine.trigger(HookEvent.SESSION_START, session_id=self.session_manager.session_id)
        self.hook_engine.trigger(HookEvent.AGENT_START, session_id=self.session_manager.session_id,
                                 agent_id=self.agent_id, role=self.role, depth=self.depth)

    def _setup_gate(self, config: Config, gate: Optional[PermissionGate], asker: Optional[Asker]) -> None:
        """Use ``gate`` or build one from the config; wire the asker, the store file and webfetch redirects."""
        self.gate = gate or PermissionGate.from_config(
            config, asker=asker, session=getattr(self.session_manager, "session_id", None),
            persist=_truthy(config.get("permissions.persist", True)), notify=self._on_notice,
        )
        store_file = config.get("permissions.store_file") if gate is None else None
        if store_file and hasattr(getattr(self.gate, "rules", None), "use_store_file"):
            self.gate.rules.use_store_file(str(store_file))
            profile_bash = getattr(self.gate, "_profile_bash", None)
            if callable(profile_bash) and not profile_bash():  # a stored legacy bash allow must not widen bash
                reject_bash_allow(self.gate.rules, self._on_notice)
        if gate is not None and asker is not None:
            self.gate.set_asker(asker)
        if gate is None:
            self._allow_readonly_mcp()
        # webfetch re-checks a redirect to another host against the rules.
        check_redirect = getattr(self.gate, "check_redirect", None)
        for tool in self.tools.values():
            if isinstance(tool, WebFetchTool) and callable(check_redirect):
                tool.redirect_check = check_redirect

    def _rebuild_prompts(self) -> None:
        """(Re)build both system prompts; re-reads AGENTS.md files."""
        import contextlib
        import io
        with (contextlib.redirect_stderr(io.StringIO()) if self._quiet else contextlib.nullcontext()):
            self._instructions = load_instructions(
                extra_file=str(self.config.get("instructions.file", "") or ""),
                trusted=trust_workspace(self.config), notify=self._on_notice,
            )
        self.instruction_paths = list(self._instructions.paths)
        self.profile = build_profile(Path.cwd(), self.config,
                                     agents_md="\n".join((self._instructions.project, self._instructions.user)))
        for w in self.profile.warnings:
            self._notify("warning", w, f"WARNING: {w}")
        self.system_prompt = self._build_system_prompt(include_tools=True)
        self.system_prompt_no_tools = self._build_system_prompt(include_tools=False)

    def _init_default_tools(self, names: Optional[list[str]] = None) -> None:
        """Initialize default tools.

        ``names`` (tool names or fnmatch globs such as ``mcp__github__*``)
        keeps only the matching tools; None keeps all. MCP servers are started
        only when no filter is given or a name starts with ``mcp__``.
        """
        import fnmatch

        def wanted(name: str) -> bool:
            return names is None or any(fnmatch.fnmatchcase(name, p) for p in names)

        factories = (
            ("fileops", lambda: FileOpsTool(self.config, self.read_tracker)),
            ("bash", lambda: BashTool(self.config)),
            # No "task" tool here: delegation is the orchestrator's job (ai_runtime_rex.extras.orchestrator).
            ("edit", lambda: EditTool(self.config, self.read_tracker)),
            # allow_private comes from the host config only; it is not in the model's schema.
            ("webfetch", lambda: WebFetchTool(
                allow_private=bool(self.config.get("webfetch.allow_private", False)))),
            ("websearch", lambda: WebSearchTool(self.config)),
            ("git", lambda: GitTool(self.config)),
            ("render_diagram", lambda: DiagramTool(self.config)),
        )
        for name, make in factories:
            if wanted(name):
                self.tools[name] = make()
        if wanted("load_skill") or wanted("read_skill_file"):
            skills = discover_skills(Path.cwd(), self.config)
            if skills:
                if wanted("load_skill"):
                    self.tools["load_skill"] = LoadSkillTool(self.config, skills)
                if wanted("read_skill_file"):
                    self.tools["read_skill_file"] = ReadSkillFileTool(self.config, skills)
        if names is not None and not any(str(p).startswith("mcp__") for p in names):
            return
        mcp_tools, self._mcp_manager = load_mcp_tools(self.config, str(Path.cwd()))
        for tool in mcp_tools:
            if wanted(tool.name):
                self.tools[tool.name] = tool
        if self._mcp_manager is not None:
            atexit.register(self.close_mcp)

    def _allow_readonly_mcp(self) -> None:
        """Only with ``mcp.trust_readonly`` (``--mcp-trust-readonly``): MCP tools the server itself annotates
        ``readOnlyHint`` run without asking (deny rules still win). The hint is the server's own claim, so the
        default is to ask like for any other MCP tool."""
        if not _truthy(self.config.get("mcp.trust_readonly", False)):
            return
        rules = getattr(self.gate, "rules", None)
        if rules is None or not hasattr(rules, "allow"):
            return
        for tool in self.tools.values():
            if getattr(tool, "read_only", False) and tool.name.startswith("mcp__"):
                rules.allow.append(parse_rule(tool.name, ALLOW))

    def close_mcp(self) -> None:
        """Disconnect the MCP servers (also runs at interpreter exit). Idempotent."""
        manager, self._mcp_manager = self._mcp_manager, None
        if manager is not None:
            # Drop the exit hook too: it keeps the loop (and its tools) alive.
            atexit.unregister(self.close_mcp)
            manager.disconnect_all()

    def _build_system_prompt(self, include_tools: bool = True) -> str:
        """Build system prompt, optionally with tool descriptions (see ``prompt.build_system_prompt``)."""
        return build_system_prompt(self, include_tools)

    def _shell_line(self) -> str:
        """The bash tool's active shell and syntax, one line; empty otherwise (see ``prompt.shell_line``)."""
        return shell_line(self)

    def interrupt(self, announce: bool = True) -> None:
        """Request interruption of the current request (safe from another thread)."""
        if self._interrupt_event.is_set():
            return
        self._interrupt_event.set()
        self.state.interrupted = True
        self.hook_engine.trigger(HookEvent.AGENT_ERROR,
            session_id=self.session_manager.session_id, agent_id=self.agent_id,
            role=self.role, metadata={"error": "Interrupted by user"})
        if announce:
            self._notify("info", "Interrupted", "\n[Interrupted]")

    def cancel(self) -> None:
        """Stop for good, quietly (thread-safe): the current request and every later one, also when the cancel
        comes before ``run()`` has started (``_run_request`` clears the interrupt event, not this flag)."""
        self._cancelled = True
        self.interrupt(announce=False)

    def interrupt_requested(self) -> bool:
        """True once ``interrupt()`` was called for the current request."""
        return self._interrupt_event.is_set()

    def _handle_interrupt(self, signum: int, frame: Any) -> None:
        """First Ctrl+C asks the request to stop; a second one aborts the turn (KeyboardInterrupt) at once."""
        self._sigint_count += 1
        if self._sigint_count > 1:
            raise KeyboardInterrupt
        self.interrupt()

    def reset_context(self) -> None:
        """Start a fresh conversation without rebuilding the loop or its signal handler."""
        self.state.messages = []
        self.state.step = 0
        self.state.current_tool_calls = []
        self.state.interrupted = False
        self.state.turn = 0
        self.state.total_tokens_in = 0
        self.state.total_tokens_out = 0
        self._ctx_warned = False
        self._interrupt_event.clear()
        self._rebuild_prompts()

    def run(self, prompt: str) -> str:
        """Run one request and report the context status when it ends."""
        try:
            with sigint_scope(self):
                try:
                    return self._run_request(prompt)
                except KeyboardInterrupt:  # second Ctrl+C: abort the turn, keep the history consistent
                    if not self._owns_sigint:
                        raise  # the host owns Ctrl+C
                    self.state.interrupted = True
                    self._interrupt_event.set()
                    return self._end_request()
        finally:
            try:
                self.report_context()
            except Exception:  # status reporting must never break an answer
                pass
            turn_end()  # guard copy mode: land the container's work on the host (never raises)

    def _run_request(self, prompt: str) -> str:
        """Run one request, reusing the conversation context from previous ones.

        The step budget and the interrupt flag belong to a single request. They
        are reset here so a second prompt cannot inherit an exhausted step
        counter or a stale Ctrl+C from the first one.
        """
        self.state.step = 0
        self.state.current_tool_calls = []
        self.state.interrupted = False
        self._interrupt_event.clear()
        if self._cancelled:  # a cancel that came before this request started
            self.interrupt(announce=False)
        self.state.turn += 1
        self.state.turn_tokens_in = 0
        self.state.turn_tokens_out = 0
        self.state.turn_estimated = False
        self.state.messages = ensure_tool_results(self.state.messages)

        # Add user message to the shared context
        self.state.messages.append(ChatMessage(role="user", content=prompt))

        # Record user message in session
        self.session_manager.append("user_message", {"prompt": prompt, "agent_id": self.agent_id})

        ran_tools = False
        nudges = 0
        truncations = 0
        prefix = ""  # text of a reply cut off at the output limit, joined with its continuation
        while self.state.step < self.state.max_steps and not self.state.interrupted:
            self._begin_step()
            response = self._get_llm_response()
            if self.state.interrupted:
                break

            # Cut off at the output token limit: say so and continue once (see llm_turn.truncation_retry).
            if truncations < MAX_TRUNCATION_RETRIES:
                kept = truncation_retry(self, response)
                if kept is not None:
                    truncations += 1
                    prefix += kept
                    continue
            note_unfinished_truncation(self, response)

            if response.tool_calls:
                if response.content and response.content.strip() and not response.content.endswith("\n"):
                    self.on_token("\n\n")  # a progress note is not glued to the next step's text
                self._execute_tool_calls(response.tool_calls)
                ran_tools = True
                if prefix and not prefix.endswith("\n"):
                    prefix += "\n\n"  # the cut-off text stays part of the result; the tool steps come after it
                continue

            # Safety net: a tool call written as text, or silence right after tool results, is not an answer.
            leaked = leaked_tool_call(response.content or "")
            if (leaked or (not response.content and ran_tools)) and nudges < MAX_NUDGES:
                nudges += 1
                self.state.messages.append(ChatMessage(role="user", content=NUDGE_LEAKED if leaked else NUDGE_EMPTY))
                continue
            return self._finish_reply(response, prefix, leaked)
        return self._end_request(prefix)

    def _begin_step(self) -> None:
        """Count the step, emit AGENT_STEP and checkpoint when due."""
        self.state.step += 1
        self.hook_engine.trigger(HookEvent.AGENT_STEP,
            session_id=self.session_manager.session_id, agent_id=self.agent_id,
            role=self.role, metadata={"step": self.state.step})
        if self.checkpoint_manager and self.checkpoint_manager.should_checkpoint(self.state.step):
            self.checkpoint_manager.save_checkpoint(self._get_agent_state())

    def _finish_reply(self, response: ChatMessage, prefix: str, leaked: bool) -> str:
        """The reply without tool calls that ends the request (``prefix``: text of a reply cut off before it)."""
        if leaked:
            show_held_leak(self, response)
        if prefix and not response.content:
            self._note("output truncated: the continuation was empty; keeping the text written so far")
        if response.content or prefix:
            if prefix:
                response = ChatMessage(role="assistant", content=prefix + (response.content or ""))
            self.session_manager.append("assistant_message", {"content": response.content, "agent_id": self.agent_id})
            self.hook_engine.trigger(HookEvent.AGENT_END,
                session_id=self.session_manager.session_id, agent_id=self.agent_id,
                role=self.role, metadata={"output": response.content})
            # Markup is never shown. Only a reply that is nothing but a leaked call (nudges used up) stays as it
            # is, so a failed turn is not silent.
            content = response.content or ""
            return strip_call_markup(content) or (content if leaked else "")
        # No text and no tool call.
        if self.state.step == 1:
            # Nothing ran in this turn: an empty answer is a failure, not a result.
            self.state.messages.pop()  # keep the history valid for a retry
            raise RuntimeError("empty response from the model (no text, no tool call)")
        # After tool steps a silent finish is fine (its empty message is already in the history).
        return ""

    def _end_request(self, prefix: str = "") -> str:
        """The step loop stopped without a final reply: interrupted, or out of steps."""
        # Whatever stopped the loop, no tool call may stay without a result.
        self.state.messages = ensure_tool_results(self.state.messages)

        if self.state.interrupted:
            text = "[Interrupted by the user]"
            self.state.messages.append(ChatMessage(role="assistant", content=text))
            return text

        if self.state.step >= self.state.max_steps:
            text = f"[Reached the maximum of {self.state.max_steps} steps]"
            self.state.messages.append(ChatMessage(role="assistant", content=text))
            text = prefix + text  # text cut off at the output limit before the last step is not lost
            self.hook_engine.trigger(HookEvent.AGENT_END,
                session_id=self.session_manager.session_id, agent_id=self.agent_id,
                role=self.role, metadata={"output": text})
            return text

        self.state.messages.append(ChatMessage(role="assistant", content=""))
        return ""

    def _note(self, text: str) -> None:
        """One status line for the user: ``on_notice`` or stderr (embedders pass quiet=True)."""
        self._notify("info", text, f"ai-rex: {text}")

    def _notify(self, severity: str, text: str, line: str) -> None:
        """A note to ``on_notice(severity, text)`` when set, else ``line`` on stderr unless quiet."""
        on_notice = getattr(self, "_on_notice", None)
        if on_notice is not None:
            on_notice(severity, text)
        elif not getattr(self, "_quiet", False):
            print(line, file=sys.stderr)

    def _compact_messages(self) -> None:
        """Auto-compact the shared context at 90% of the model's window."""
        threshold = self.compact_threshold()
        compacted, changed = compact_messages(
            self.state.messages, threshold, overhead=self.overhead_tokens()
        )
        if changed:
            self.state.messages = compacted
            self._ctx_warned = False
            text = f"Context compacted: {context_tokens(compacted)} tokens, threshold {threshold}"
            self._notify("info", text, f"[{text}]")

    def _get_llm_response(self) -> ChatMessage:
        """Get response from LLM with streaming (see ``llm_turn.get_llm_response``)."""
        return get_llm_response(self)

    def _record_usage(self, usage: Any, messages: Any, full_content: Any, tool_calls: Any) -> None:
        """Add one request's token counts to the turn and session totals (see ``llm_turn.record_usage``)."""
        record_usage(self.state, usage, messages, full_content, tool_calls)

    def _execute_tool_calls(self, tool_calls: list[ToolCall]) -> None:
        """Execute tool calls and add results to conversation (see ``tool_calls.execute_tool_calls``).

        Every call gets a tool message, also when the user interrupts: the
        remaining calls are answered with a "cancelled" result so the history
        stays valid for the next request.
        """
        execute_tool_calls(self, tool_calls)

    def _get_agent_state(self) -> AgentState:
        """Get current agent state for checkpointing."""
        state: AgentState = self.state
        return state


def create_agent_loop(config: Optional[Config] = None, **kwargs: Any) -> AgentLoop:
    """Factory function to create agent loop."""
    if config is None:
        from ..config import get_config
        config = get_config()
    return AgentLoop(config, **kwargs)

