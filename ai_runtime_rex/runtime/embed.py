# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-4-8, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Embed facade (moved from ``rex_runtime_lib``): a thin in-process ``Session`` over ``ai_runtime_rex.core.AgentLoop``,
the ``GatewayLLM`` composition seam (any OpenAI chat callable, e.g. an in-process kiko gateway), and a one-call
ACP launcher. Wiring only; no agent logic is added. The top-level ``rex_runtime_lib`` package is gone (arch step 1b).
"""

from __future__ import annotations

import collections
import dataclasses
import queue
import re
import threading
from collections.abc import Generator, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Callable, Iterator, Optional

from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.agent.context_status import switch_model
from ai_runtime_rex.core.agent.gate import resolve_mode
from ai_runtime_rex.core.config.config import MASK
from ai_runtime_rex.core.tools.bash import config_shell
from ai_runtime_rex.core.agent.gate import DENY, DenyAsker, PermissionRequest, strip_internal
from ai_runtime_rex.core.config import Config, get_config
from ai_runtime_rex.core.llm.client import ChatCompletion, ChatCompletionChunk, ChatMessage

# chat(body) -> dict (non-stream) or an iterable of OpenAI chunk dicts (stream).
ChatCallable = Callable[[dict[str, Any]], "dict[str, Any] | Iterable[dict[str, Any]]"]


class GatewayLLM:
    """An ``llm_client`` for ``AgentLoop`` backed by any OpenAI chat-completions callable.

    ``chat`` is called with an OpenAI request body; with ``body["stream"]`` true it must return an iterable of
    ``chat.completion.chunk`` dicts, otherwise a single ``chat.completion`` dict. A
    ``kiko_runtime_lib.Gateway.chat`` already matches this, so ``GatewayLLM(gw.chat, model=...)`` composes the
    agent with an in-process kiko gateway.
    """

    def __init__(self, chat: ChatCallable, model: str, *, context_window: Optional[int] = None) -> None:
        self._chat = chat
        self.default_model = model
        self._context_window = context_window

    def chat_completion(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        stream: bool = False,
    ) -> "ChatCompletion | Iterator[ChatCompletionChunk]":
        body: dict[str, Any] = {
            "model": model or self.default_model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "stream": stream,
        }
        if tools:
            body["tools"] = tools
        if tool_choice:
            body["tool_choice"] = tool_choice
        if max_tokens:
            body["max_tokens"] = max_tokens
        out = self._chat(body)
        if stream:
            return (ChatCompletionChunk.from_dict(d) for d in out)  # type: ignore[union-attr, arg-type]
        return ChatCompletion.from_dict(out)  # type: ignore[arg-type]

    def context_window(self, model: Optional[str] = None) -> Optional[int]:
        """The window the loop may probe; None lets the loop fall back to its own model table."""
        return self._context_window


def llm_from_gateway(gateway: Any, model: str, *, context_window: Optional[int] = None) -> GatewayLLM:
    """Wrap a ``kiko_runtime_lib.Gateway`` (anything with ``.chat(body)``) as a rex ``llm_client``."""
    return GatewayLLM(gateway.chat, model, context_window=context_window)


_DONE = object()  # sentinel: the worker thread finished
_PENDING_NOTICES = 100  # notices kept between streams (e.g. from the constructor); the oldest go first


@dataclass
class AgentEvent:
    """One streamed event. ``kind`` is 'token' | 'tool_start' | 'tool_end' | 'permission' | 'permission_done' |
    'context' | 'notice' | 'final' | 'error'. ``data`` carries the payload of the newer kinds: the
    ``PermissionRequest`` fields for 'permission', ``{"id", "decision"}`` for 'permission_done', the context status
    for 'context', ``{"severity": "info" | "warning"}`` for 'notice' (``text`` = the note), the turn's token counts
    ``{"input_tokens", "output_tokens", "estimated"}`` for 'final'."""

    kind: str
    text: str = ""
    name: str = ""
    args: dict[str, Any] | None = None
    result: Any = None
    data: dict[str, Any] | None = None


# The stream worker of the Session that is running a turn: the gate asks on that thread, so a gate shared by two
# Sessions still reports each question only to the stream that caused it.
_turn = threading.local()


def _answer_text(answer: Any) -> str:
    """The answer as event text (a str-Enum gives its value); the gate itself sees the raw answer."""
    return answer if isinstance(answer, str) else str(getattr(answer, "value", answer))


class _EventAsker:
    """Wraps the real asker: reports the question ('permission') and the answer ('permission_done') to the stream
    of the turn running on this thread (none outside ``Session.stream``). The inner answer is returned unchanged;
    a failing asker still fails (the gate denies) and its event says 'deny'."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def ask(self, request: PermissionRequest) -> Any:
        emit: Optional[Callable[[AgentEvent], None]] = getattr(_turn, "emit", None)
        if emit is None:
            return self.inner.ask(request)
        emit(AgentEvent("permission", text=request.summary, name=request.tool, data=dataclasses.asdict(request)))
        decision = DENY
        try:
            answer = self.inner.ask(request)
            decision = _answer_text(answer)
            return answer
        finally:
            emit(AgentEvent("permission_done", name=request.tool, data={"id": request.id, "decision": decision}))


def _build_config(config: Optional[Config], endpoint: Optional[dict], model: Optional[str],
                  overrides: Optional[dict]) -> Config:
    """Resolve a rex ``Config``. ``endpoint`` (base_url / api_key / model) injects an OpenAI-compatible backend
    for the default HTTP client; with an injected ``llm_client`` it is unused and may be omitted."""
    if config is not None:
        cfg = config
    elif endpoint is not None:
        data: dict[str, Any] = {"liteLLM": dict(endpoint)}
        if model and "model" not in data["liteLLM"]:
            data["liteLLM"]["model"] = model
        cfg = Config(data)
    else:
        cfg = get_config()
    for key, value in (overrides or {}).items():
        cfg.set(key, value)
    if model:
        cfg.set("liteLLM.model", model)
    return cfg


class Session:
    """One agent session. ``send`` blocks and returns the final text; ``stream`` yields events as they happen.

    A ``gate=`` passed in belongs to one Session: the Session installs its asker on it. If a gate is shared anyway,
    the last Session's asker answers, and each question is reported only to the stream whose turn asked it."""

    def __init__(
        self,
        *,
        config: Optional[Config] = None,
        endpoint: Optional[dict[str, Any]] = None,
        llm_client: Any = None,
        model: Optional[str] = None,
        tools: Optional[list[str]] = None,
        role: str = "CODER",
        on_token: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_end: Optional[Callable[[Any], None]] = None,
        config_overrides: Optional[dict[str, Any]] = None,
        **loop_kwargs: Any,
    ) -> None:
        self._cfg = _build_config(config, endpoint, model, config_overrides)
        self._user_on_token = on_token
        self._user_on_tool_start = on_tool_start
        self._user_on_tool_end = on_tool_end
        self._sink: "queue.Queue[AgentEvent] | None" = None
        self._user_on_context = loop_kwargs.pop("on_context", None)
        self._last_context: Optional[dict[str, Any]] = None
        self._user_on_notice = loop_kwargs.pop("on_notice", None)
        self._pending: "collections.deque[AgentEvent]" = collections.deque(maxlen=_PENDING_NOTICES)
        # One lock for the notice routing: the sink, the pending queue and the stream state change together.
        self._notice_lock = threading.Lock()
        # Held by a model switch and by a turn start (always taken before _notice_lock): a turn never starts
        # while set_model is switching, and a switch never runs during a turn.
        self._switch_lock = threading.RLock()  # re-entrant: an on_context callback may call set_model
        self._streaming = False  # a stream() is being read
        self._closing = False  # a stream() is ending: late notes of its worker are not kept for the next one
        self._turn_active = False  # a turn runs (stream or send): set_model waits for its end
        self._next_model: Optional[str] = None  # the model set_model asked for during the turn
        # Engine notes become 'notice' events when the loop is quiet (embedded) or the caller asks for them; a plain
        # Session keeps printing them on stderr like the CLI.
        self._forward_notices = bool(loop_kwargs.get("quiet")) or self._user_on_notice is not None
        if self._forward_notices:
            loop_kwargs["on_notice"] = self._on_notice
        gate = loop_kwargs.get("gate")
        inner = loop_kwargs.pop("asker", None) or (gate.asker if gate is not None else DenyAsker())
        if isinstance(inner, _EventAsker):  # a gate already wrapped by another Session: never wrap twice
            inner = inner.inner
        self.loop = create_agent_loop(
            self._cfg,
            llm_client=llm_client,
            tool_names=tools,
            role=role,
            on_token=self._on_token,
            on_tool_start=self._on_tool_start,
            on_tool_end=self._on_tool_end,
            on_context=self._on_context,
            asker=_EventAsker(inner),
            **loop_kwargs,
        )

    # -- callbacks: forward to the user's hooks and, while streaming, to the sink --
    def _emit(self, event: AgentEvent) -> None:
        sink = self._sink
        if sink is not None:
            sink.put(event)

    def _on_context(self, status: dict) -> None:
        # Held until the turn's 'final' / 'error' is queued, so 'context' follows it (the loop reports before).
        self._last_context = dict(status)
        if self._user_on_context:
            self._user_on_context(status)

    def _on_notice(self, severity: str, text: str) -> None:
        # Outside a stream (constructor, send) the notice waits for the next stream; while a stream is closing
        # it is dropped (nobody reads it, and it belongs to the old turn). The user callback always gets it.
        event = AgentEvent("notice", text=text, data={"severity": severity})
        with self._notice_lock:
            if self._sink is not None:
                self._sink.put(event)
            elif not self._closing:
                self._pending.append(event)
        if self._user_on_notice:
            self._user_on_notice(severity, text)

    def _on_token(self, text: str) -> None:
        if self._sink is not None:
            self._sink.put(AgentEvent("token", text=text))
        if self._user_on_token:
            self._user_on_token(text)

    def _on_tool_start(self, name: str, args: dict) -> None:
        if self._sink is not None:
            self._sink.put(AgentEvent("tool_start", name=name, args=strip_internal(args)))
        if self._user_on_tool_start:
            self._user_on_tool_start(name, args)

    def _on_tool_end(self, result: Any) -> None:
        if self._sink is not None:
            self._sink.put(AgentEvent("tool_end", name=getattr(result, "tool_name", ""), result=result))
        if self._user_on_tool_end:
            self._user_on_tool_end(result)

    def send(self, message: str) -> str:
        """Send a user message and block until the agent finishes; returns the final assistant text."""
        with self._switch_lock, self._notice_lock:
            self._turn_active = True
        try:
            return self.loop.run(message)
        finally:
            self._end_turn()

    def _turn_usage(self) -> dict[str, Any]:
        """Token counts of the turn that just ended: ``{"input_tokens", "output_tokens", "estimated"}``."""
        state = self.loop.state
        return {"input_tokens": int(getattr(state, "turn_tokens_in", 0) or 0),
                "output_tokens": int(getattr(state, "turn_tokens_out", 0) or 0),
                "estimated": bool(getattr(state, "turn_estimated", False))}

    def _end_turn(self) -> None:
        """The turn is over: apply a model switch requested during it (on the turn's thread, between turns).
        Never raises: a failed switch, or a notice callback that fails while reporting it, must not hang the stream
        or hide the turn's own result; the failure becomes a warning notice."""
        with self._switch_lock:
            with self._notice_lock:
                name, self._next_model, self._turn_active = self._next_model, None, False
            if not name:
                return
            try:
                error = switch_model(self.loop, self._cfg, name)["error"]
            except Exception as exc:
                error = f"model switch to {name} failed: {exc}"
        if error:
            try:
                self.loop._notify("warning", error, f"ai-rex: {error}")
            except Exception:  # NOSONAR S5754 - the user's notice callback failed; the event is already queued
                pass

    def stream(self, message: str) -> Generator[AgentEvent, None, None]:
        """Send a user message and yield ``AgentEvent``s (tokens, tool start/end, permission questions and
        answers, engine notices) as they happen, then a 'final' event (or 'error') followed by a 'context' event
        with the context status. Notices raised outside a stream (e.g. by the constructor) come first. The loop runs
        on a worker thread; leaving the iteration early interrupts it."""
        q: "queue.Queue[AgentEvent]" = queue.Queue()
        with self._switch_lock, self._notice_lock:
            while self._pending:
                q.put(self._pending.popleft())
            self._sink = q
            self._streaming = self._turn_active = True
        self._last_context = None
        done: "queue.Queue[object]" = queue.Queue()

        def work() -> None:
            _turn.emit = self._emit
            try:
                final = self.loop.run(message)
                q.put(AgentEvent("final", text=final or "", data=self._turn_usage()))
            except BaseException as exc:  # NOSONAR S5754 - worker thread: every failure becomes an "error" event so the caller never hangs
                q.put(AgentEvent("error", text=str(exc)))
            finally:
                try:
                    self._end_turn()  # a model switch asked for during the turn; its status replaces the turn's
                    if self._last_context is not None:
                        q.put(AgentEvent("context", data=self._last_context))
                finally:
                    _turn.emit = None
                    done.put(_DONE)  # always: the reader waits for it

        worker = threading.Thread(target=work, name="rex-session", daemon=True)
        worker.start()
        try:
            finished = False
            while not (finished and q.empty()):
                try:
                    yield q.get(timeout=0.05)
                except queue.Empty:
                    if not finished and not done.empty():
                        finished = True
        finally:
            with self._notice_lock:
                self._sink = None
                self._closing = True
            if worker.is_alive() and done.empty():
                # The caller stopped iterating (break, close, exception): stop the loop instead of waiting for
                # the whole remaining task. It ends at the next streamed chunk or step. No 'Interrupted' notice:
                # nobody reads this stream any more and it must not leak into the next one.
                self.loop.interrupt(announce=not self._forward_notices)
            worker.join()
            with self._notice_lock:
                self._closing = self._streaming = False

    def interrupt(self) -> None:
        """Ask the running agent to stop at the next step (same as the CLI's Ctrl+C). With notice events the
        'Interrupted' notice comes only while a stream runs (a stop between turns must not open the next one)."""
        self.loop.interrupt(announce=self._streaming or not self._forward_notices)

    def reset(self) -> None:
        """Forget the conversation so far; the next message starts a fresh context."""
        self.loop.reset_context()

    def set_model(self, name: str) -> dict[str, Any]:
        """Switch the model of the next request (see ``context_status.switch_model``, shared with the JSONL
        bridge's ``model`` command). Returns ``{"model", "context", "error"}``. During a turn the switch is only
        recorded and takes effect when the turn ends; the status returned is computed for that model without
        touching the running turn (no callback, no warning). May block once per new model (window probe)."""
        if not name:
            raise ValueError("empty model name")
        with self._switch_lock:
            with self._notice_lock:
                deferred = self._turn_active
                if deferred:
                    self._next_model = name
            if not deferred:  # between turns: switch now; a turn starting meanwhile waits for the lock
                return switch_model(self.loop, self._cfg, name)
        try:
            return {"model": name, "context": self.loop.context_status(name), "error": None}
        except Exception as exc:
            return {"model": name, "context": None, "error": f"context estimate failed: {exc}"}

    def context_usage(self) -> dict[str, Any]:
        """The loop's context status ``{"used","limit","percent","model","source"}`` (no callback)."""
        return self.loop.context_status()

    def list_models(self) -> list[str]:
        """The model ids the backend offers (``GET <api base>/models`` of the OpenAI-compatible client); [] when
        the client cannot list (e.g. the Anthropic adapter). Blocks on the network; an HTTP failure raises."""
        lister = getattr(self.loop.llm, "list_models", None)
        if not callable(lister):
            return []
        return [str(m.get("id")) if isinstance(m, dict) else str(m) for m in lister()
                if not isinstance(m, dict) or m.get("id")]

    def status(self) -> dict[str, Any]:
        """A plain dict for a status line or a doctor (TUI plan E5); never a key: ``model``, ``base_url`` (user
        info masked, no query), ``tools_mode`` (local / guard / sandbox), ``shell`` (``{"name", "path"}`` of the
        local shell the bash tool uses, or None), ``allow_buffer`` (``{"entries", "size"}`` or None) and
        ``max_steps``."""
        loop, cfg = self.loop, self._cfg
        bash = getattr(loop, "tools", {}).get("bash")
        shell = getattr(bash, "shell", None) or config_shell(cfg)
        buffer = getattr(getattr(getattr(loop, "gate", None), "rules", None), "buffer", None)
        return {
            "model": str(cfg.get("liteLLM.model") or ""),
            "base_url": _public_url(cfg.get("liteLLM.base_url")),
            "tools_mode": resolve_mode(cfg),
            "shell": {"name": shell.kind, "path": shell.path} if shell is not None else None,
            "allow_buffer": {"entries": len(buffer.entries()), "size": buffer.size} if buffer is not None else None,
            "max_steps": loop.state.max_steps,
        }


def _public_url(url: Any) -> Optional[str]:
    """``url`` without what may carry a secret (None when unset): query and fragment dropped, everything before
    the last '@' of the rest masked (scheme kept), with or without a scheme; "<invalid url>" when unparsable."""
    if not url:
        return None
    from urllib.parse import urlsplit
    text = str(url).split("#", 1)[0].split("?", 1)[0]
    try:
        urlsplit(text)
    except ValueError:
        return "<invalid url>"
    at = text.rfind("@")
    if at < 0:
        return text
    scheme = re.match(r"(?:[A-Za-z][A-Za-z0-9+.-]*:)?//", text)
    return (scheme.group(0) if scheme else "") + MASK + text[at:]


def serve_acp(
    *,
    config: Optional[Config] = None,
    endpoint: Optional[dict[str, Any]] = None,
    model: Optional[str] = None,
    local_tools: bool = False,
    stream_in: Optional[IO[str]] = None,
    stream_out: Optional[IO[str]] = None,
    config_path: Optional[Path | str] = None,
    env_file: Optional[Path | str] = None,
    config_overrides: Optional[dict[str, Any]] = None,
) -> int:
    """Launch the existing rex ACP server (JSON-RPC over stdio) for IDE clients. Blocks until the client
    disconnects; returns its exit code. Pure wrapper over ``ai_runtime_rex.core.acp.run_acp``."""
    from ai_runtime_rex.core.acp import run_acp

    cfg = _build_config(config, endpoint, model, config_overrides)
    return run_acp(cfg, model=model, local_tools=local_tools, stream_in=stream_in, stream_out=stream_out,
                   config_path=config_path, env_file=env_file)
