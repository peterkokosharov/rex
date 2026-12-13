# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""JSON-lines stdio bridge for external UIs (the C++ Turbo Vision front-end).

Wire format, one JSON object per line:

    UI -> rex:  {"type":"chat","text":"..."}
                {"type":"reset"}
                {"type":"model","model":"..."}
                {"type":"command","name":"model","value":"..."}
                {"type":"command","name":"reset|sessions"}
                {"type":"permission_reply","id":"perm-1","decision":"allow_once|allow_always|allow_always_folder|deny"}
                {"type":"stop"}
                {"type":"bye"}

    rex -> UI:  {"type":"permission","id":"perm-1","tool":"...","kind":"...","summary":"...","detail":"...","args":{...},"rule":null,"reason":"",
                 "remember":"read src/a.py","remember_folder":"src","detail_format":"text|diff"}
                {"type":"ready","model":"...","instructions":[paths],"session":"<id>"}  (instructions only when AGENTS.md
                                                files were loaded; session only with --session / --continue)
                {"type":"token","text":"..."}
                {"type":"tool_start","name":"...","args":{...}}
                {"type":"tool_end","ok":true,"error":null,"name":"...","ms":N,"preview":"..."[,"diff":"..."]}
                {"type":"final","text":"..."}
                {"type":"error","message":"..."}
                {"type":"reset_ok"[,"session":"<new id>"]}
                {"type":"history",...} / {"type":"sessions",...}   (sessions: see jsonl_sessions.py)
                {"type":"model_ok","model":"..."}
                {"type":"context","used":N,"limit":N,"percent":N,"model":"...","source":"config|endpoint|table|name|default"[,"warning":true]}
                {"type":"bye"}

``context`` follows every ``final`` and every ``model_ok`` (recomputed against
the new model's window); ``warning`` appears only once per arm, when the
estimate first reaches ``context.warn_percent`` (default 80). ``tool_end``: ``ms`` since the matching
``tool_start`` (0 without one), ``preview`` the result text cut at 2000 characters ("" after an error), ``error`` cut at 2000 too; secret-looking
values are masked in ``preview``, ``error`` and ``diff`` (``mask_text``), ``diff`` the
unified diff of an edit (never inside ``preview``). Exception: ``permission`` and ``tool_start`` of a shell tool
(``bash``, ``git``) carry the command RAW (the approver must see what will run); ``has_secret: true`` is added when masking
would have changed it (see ``approval_card``).

Everything is written to stdout with an explicit flush, because the caller
reads line by line from a pipe. Human-readable diagnostics stay on stderr.
One AgentLoop lives for the whole session, so conversation context survives
across ``chat`` messages and is cleared only by ``reset``.

Permissions: when the gate must ask, :class:`JsonlAsker` emits ``permission``
and blocks the loop until the UI answers with ``permission_reply`` (same
``id``). ``remember`` is what "always" stores in the allow buffer and ``remember_folder`` the folder offered
for ``allow_always_folder`` (both "" without a buffer, e.g. ``--jsonl`` without ``--allow-buffer``; then
"always" is an exact allow rule). The reply is read by the reader thread, so it works while ``chat`` is
running. Anything but ``allow_once`` / ``allow_always`` / ``allow_always_folder`` is a deny; a reply with an
unknown or already answered id gets ``error`` "unknown permission id: <id>". ``stop``,
``bye``, a closed stdin, or no answer within ``permissions.ask_timeout``
seconds (default 300) deny every open question; ``stop`` (and ``bye`` during a
request) also interrupts the loop. A question asked after the loop was
interrupted is denied at once, without a ``permission`` event.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from typing import Any, Callable, IO, Optional

from ..agent import create_agent_loop
from ..agent.context_status import switch_model
from ..agent.gate import ALLOW_ALWAYS, ALLOW_ALWAYS_FOLDER, ALLOW_ONCE, DENY, MAX_DETAIL_CHARS, PermissionRequest
from ai_runtime_rex.textmask import mask_deep, mask_text
from .jsonl_sessions import JsonlSessions

Eof = object()
DEFAULT_ASK_TIMEOUT = 300.0
PREVIEW_CHARS = 2000
ANSWERS = (ALLOW_ONCE, ALLOW_ALWAYS, ALLOW_ALWAYS_FOLDER)


SHELL_TOOLS = frozenset({"bash", "git"})   # tools whose arguments are a command line that will run


def approval_card(request: PermissionRequest) -> dict[str, Any]:
    """The text fields of a ``permission`` event. A shell command is shown RAW, exactly as it will run: a masker
    cannot follow every shell's parsing (brace expansion, quoting rules), and an approver must see what he
    approves. When masking would have changed something, ``has_secret`` is true and the page adds one line "contains
    a secret-looking value". Other tools (file diffs) keep masked text. Masking protects stored text, not this card."""
    summary, detail, args = request.summary, request.detail, request.args
    if request.tool in SHELL_TOOLS:
        looks = mask_text(summary) != summary or mask_text(detail) != detail or mask_deep(args) != args
        return {"summary": summary, "detail": detail, "args": args, **({"has_secret": True} if looks else {})}
    return {"summary": mask_text(summary), "detail": mask_text(detail), "args": mask_deep(args)}


class JsonlAsker:
    """Gate asker that asks the front-end over the JSONL bridge."""

    def __init__(self, bridge: "JsonlBridge", timeout: float = DEFAULT_ASK_TIMEOUT) -> None:
        self.bridge = bridge
        self.timeout = timeout
        self._lock = threading.Lock()
        self._pending: dict[str, list[Any]] = {}  # id -> [event, decision]
        self._closed = False

    def _interrupted(self) -> bool:
        check = getattr(self.bridge.loop, "interrupt_requested", None)
        try:
            return bool(check()) if callable(check) else False
        except Exception:
            return False

    def ask(self, request: PermissionRequest) -> str:
        slot: list[Any] = [threading.Event(), DENY]
        with self._lock:
            if self._closed:
                return DENY
            self._pending[request.id] = slot
        try:
            # Checked after the slot is registered: a stop that lands before this
            # check is seen here, one that lands after it denies the slot.
            if self._interrupted():
                return DENY
            card = approval_card(request)
            self.bridge.emit(
                "permission",
                id=request.id,
                tool=request.tool,
                kind=request.kind,
                **card,
                rule=request.rule,
                reason=request.reason,
                remember=request.remember,
                remember_folder=request.remember_folder,
                detail_format=request.detail_format,
            )
            if not slot[0].wait(self.timeout):
                return DENY
            answer: str = slot[1]
            return answer
        finally:
            with self._lock:
                self._pending.pop(request.id, None)

    def reply(self, request_id: Any, decision: Any) -> bool:
        """Deliver an answer; returns False for an unknown or already answered id."""
        with self._lock:
            slot = self._pending.get(request_id) if isinstance(request_id, str) else None
        if slot is None or slot[0].is_set():
            return False
        slot[1] = decision if isinstance(decision, str) and decision in ANSWERS else DENY
        slot[0].set()
        return True

    def deny_all(self, closed: bool = False) -> None:
        """Deny every open question (stop, bye, closed stdin).

        ``closed`` marks stdin as gone: questions asked later are denied at once.
        """
        with self._lock:
            if closed:
                self._closed = True
            slots = list(self._pending.values())
        for slot in slots:
            if not slot[0].is_set():
                slot[1] = DENY
                slot[0].set()


class JsonlBridge:
    """Persistent agent driven by JSON lines on stdin/stdout."""

    def __init__(
        self,
        config: Any,
        loop_factory: Optional[Callable[["JsonlBridge"], Any]] = None,
        stream: Optional[IO[str]] = None,
        out: Optional[IO[str]] = None,
        sessions: Optional[JsonlSessions] = None,
    ) -> None:
        self.config = config
        self.sessions = sessions if sessions is not None else JsonlSessions(config)
        self.stream = stream if stream is not None else sys.stdin
        self.out = out if out is not None else sys.stdout
        self._loop_factory = loop_factory or self._default_loop_factory
        self._queue: queue.Queue[Any] = queue.Queue()
        self._emit_lock = threading.Lock()
        self.loop: Any = None
        self.tokens: list[str] = []
        self._pending_context: Optional[dict] = None
        self._tool_started: Optional[tuple[str, float]] = None  # (name, monotonic) of the running tool
        self._busy = False  # a chat request is running
        try:
            timeout = float(config.get("permissions.ask_timeout", DEFAULT_ASK_TIMEOUT))
        except (TypeError, ValueError):
            timeout = DEFAULT_ASK_TIMEOUT
        self.asker = JsonlAsker(self, timeout if timeout > 0 else DEFAULT_ASK_TIMEOUT)

    # ---------- output ----------

    def emit(self, kind: str, /, **fields: Any) -> None:
        payload = {"type": kind}
        payload.update(fields)
        line = json.dumps(payload, ensure_ascii=False)
        with self._emit_lock:
            self.out.write(line + "\n")
            self.out.flush()

    def on_token(self, token: str) -> None:
        if not token:
            return
        self.tokens.append(token)
        self.emit("token", text=token)

    def on_tool_start(self, name: str, args: dict) -> None:
        self._tool_started = (name, time.monotonic())
        shown = {k: v for k, v in (args or {}).items() if not k.startswith("_")}
        if name in SHELL_TOOLS:   # a command is shown exactly as it will run (see approval_card)
            self.emit("tool_start", name=name, args=shown, **({"has_secret": True} if mask_deep(shown) != shown else {}))
        else:
            self.emit("tool_start", name=name, args=mask_deep(shown))

    def on_tool_end(self, result: Any) -> None:
        started, self._tool_started = self._tool_started, None
        name = getattr(result, "tool_name", None) or (started[0] if started else "")
        ms = int(round((time.monotonic() - started[1]) * 1000)) if started and started[0] == name else 0
        error = getattr(result, "error", None)
        error = clip(mask_text(error), PREVIEW_CHARS) if isinstance(error, str) else error
        ok = bool(getattr(result, "success", False))
        preview, diff = tool_preview(getattr(result, "result", None) if ok else None)
        extra = {"diff": diff} if diff else {}
        self.emit("tool_end", ok=ok, error=error, name=name, ms=ms, preview=preview, **extra)

    def on_context(self, status: dict) -> None:
        """Keep the newest status; it is sent after ``final`` / ``model_ok``."""
        self._pending_context = dict(status)

    def _flush_context(self) -> None:
        status, self._pending_context = self._pending_context, None
        if status:
            self.emit("context", **status)

    # ---------- setup ----------

    def _default_loop_factory(self, bridge: "JsonlBridge") -> Any:
        return create_agent_loop(
            self.config,
            on_token=self.on_token,
            on_tool_start=self.on_tool_start,
            on_tool_end=self.on_tool_end,
            on_context=self.on_context,
        )

    def _ensure_loop(self) -> Any:
        if self.loop is None:
            self.loop = self._loop_factory(self)
            if hasattr(self.loop, "on_context"):
                self.loop.on_context = self.on_context
            gate = getattr(self.loop, "gate", None)
            if gate is not None and hasattr(gate, "set_asker"):
                gate.set_asker(self.asker)
        return self.loop

    # ---------- input ----------

    def _reader(self) -> None:
        try:
            for line in self.stream:
                line = line.strip()
                if line:
                    self._dispatch_line(line)
        except (OSError, ValueError) as exc:
            self._queue.put({"type": "_invalid", "message": str(exc)})
        finally:
            self.asker.deny_all(closed=True)
            self._queue.put(Eof)

    def _dispatch_line(self, line: str) -> None:
        """One input line: replies and stop act at once (the main thread may be inside loop.run()), the rest queue."""
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            self._queue.put({"type": "_invalid", "message": str(exc)})
            return
        if not isinstance(item, dict):
            self._queue.put({"type": "_invalid", "message": "expected a JSON object"})
            return
        kind = item.get("type")
        if kind == "permission_reply":
            # A reply must reach the blocked asker, so it never goes through the queue.
            if not self.asker.reply(item.get("id"), item.get("decision")):
                # Unknown, late (timed out / denied by stop) or repeated id.
                self.emit("error", message=f"unknown permission id: {item.get('id')}")
            return
        loop = self.loop
        if kind == "bye":
            # Interrupt first, then deny: a question asked in between sees the interrupt (see JsonlAsker.ask).
            if self._busy and loop is not None and hasattr(loop, "interrupt"):
                loop.interrupt()
            self.asker.deny_all(closed=True)
        elif kind == "stop":
            # Stop must reach the running request immediately, not after it finishes.
            if loop is not None and hasattr(loop, "interrupt"):
                loop.interrupt()
                self.asker.deny_all()
                return
            self.asker.deny_all()
        self._queue.put(item)

    # ---------- commands ----------

    def _handle_chat(self, item: dict) -> None:
        text = item.get("text") or item.get("prompt") or item.get("message") or ""
        if not isinstance(text, str) or not text:
            self.emit("error", message="empty chat text")
            return
        self.tokens = []
        self._pending_context = None
        loop = self._ensure_loop()
        self._busy = True
        try:
            response = loop.run(text)
        except Exception as exc:  # protocol must never die on one bad request
            self._pending_context = None
            self.emit("error", message=mask_text(str(exc)))  # provider errors can echo headers
            return
        finally:
            self._busy = False
            problem = self.sessions.save(loop)
            if problem:
                self.emit("error", message=mask_text(problem))
        self.emit("final", text=response or "".join(self.tokens))
        state = getattr(loop, "state", None)
        if state is not None and hasattr(state, "turn_tokens_in"):
            self.emit(
                "usage",
                turn={"input_tokens": state.turn_tokens_in, "output_tokens": state.turn_tokens_out},
                session={"input_tokens": state.total_tokens_in, "output_tokens": state.total_tokens_out},
                estimated=bool(state.turn_estimated),
            )
        self._flush_context()

    def _handle_model(self, name: str) -> None:
        if not name:
            self.emit("error", message="empty model name")
            return
        loop = self._ensure_loop()
        # The new model has its own window: switch_model recomputes the status right away (on_context keeps it).
        self._pending_context = None
        result = switch_model(loop, self.config, name)
        self.emit("model_ok", model=name)
        if result["error"]:
            self.emit("error", message=mask_text(result["error"]))
        elif self._pending_context is None and result["context"] is not None:
            self._pending_context = result["context"]
        self._flush_context()

    def _reset(self) -> None:
        self._ensure_loop().reset_context()
        self.tokens = []
        self.emit("reset_ok", **self.sessions.reset())

    def _handle_command(self, item: dict) -> None:
        name = str(item.get("name") or "")
        if name == "model":
            self._handle_model(str(item.get("value") or ""))
        elif name == "reset":
            self._reset()
        elif name == "sessions":
            self.emit("sessions", items=self.sessions.listing())
        else:
            self.emit("error", message=f"unknown command: {name}")

    def _dispatch(self, item: dict) -> bool:
        """Handle one command. Return False when the bridge should stop."""
        kind = item.get("type")
        if kind == "chat":
            self._handle_chat(item)
        elif kind == "reset":
            self._reset()
        elif kind == "model":
            self._handle_model(str(item.get("model") or ""))
        elif kind == "command":
            self._handle_command(item)
        elif kind == "stop":
            loop = self._ensure_loop()
            if hasattr(loop, "interrupt"):
                loop.interrupt()
        elif kind == "_invalid":
            self.emit("error", message=str(item.get("message") or "invalid input"))
        elif kind == "bye":
            self.emit("bye")
            return False
        else:
            self.emit("error", message=f"unknown type: {kind}")
        return True

    def run(self) -> int:
        self._ensure_loop()
        extra: dict[str, Any] = {}
        paths = list(getattr(self.loop, "instruction_paths", None) or [])
        if paths:
            extra["instructions"] = paths
        history = self.sessions.attach(self.loop)
        extra.update(self.sessions.ready_fields())
        self.emit("ready", model=self.config.get("liteLLM.model", ""), **extra)
        if self.sessions.error:
            self.emit("error", message=self.sessions.error)
        if history:
            self.emit("history", session=self.sessions.store.id if self.sessions.store else "", messages=history)
        reader = threading.Thread(target=self._reader, daemon=True)
        reader.start()

        while True:
            item = self._queue.get()
            if item is Eof:
                self.emit("bye")
                break
            if not self._dispatch(item):
                break
        return 0


def clip(text: str, limit: int) -> str:
    """``text`` cut at ``limit`` characters with a "... (truncated)" line when it was longer."""
    return text if len(text) <= limit else text[:limit] + "\n... (truncated)"


def tool_preview(value: Any) -> tuple[str, str]:
    """(preview text cut at PREVIEW_CHARS, diff) for a tool result; a dict's ``diff`` is taken out of the preview.
    Secret-looking values are masked in both (``mask_deep``), before cutting."""
    diff = ""
    value = mask_deep(value)
    if isinstance(value, dict) and isinstance(value.get("diff"), str):
        diff = clip(value["diff"], MAX_DETAIL_CHARS)
        value = {k: v for k, v in value.items() if k != "diff"}
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    return text[:PREVIEW_CHARS], diff


def force_utf8_stdio() -> None:
    """Make stdin/stdout/stderr UTF-8 regardless of the OS code page.

    On Windows a piped stdio defaults to the ANSI code page (e.g. cp1251), which
    corrupts the JSON seen by front-ends. Streams without ``reconfigure``
    (replaced by tests or wrappers) are left alone.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def run_jsonl(config: Any, session: Optional[str] = None, continue_last: bool = False, **kwargs: Any) -> int:
    """Convenience wrapper used by ``python3 -m runtime --jsonl [--session ID | --continue]``."""
    if "stream" not in kwargs and "out" not in kwargs:
        force_utf8_stdio()
    kwargs.setdefault("sessions", JsonlSessions(config, session, continue_last))
    return JsonlBridge(config, **kwargs).run()
