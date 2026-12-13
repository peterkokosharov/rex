# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""``ChatController``: the chat of ``rex cli`` (step C1): JSONL events of the engine child become transcript entries
and status segments, permission questions open a modal box and the answer goes back, turns start, stop and end.
Events arrive on a reader thread and are drained once per UI turn (``post_once``); views are touched on the UI thread
only. The controller never decides a permission; Esc, a closed box or no answer is Deny (toolkit permission box)."""

from __future__ import annotations

import collections
import json
import threading
from typing import Any, Optional

from py_vision_free import Command
from py_vision_free.events import command_event
from py_vision_free.widgets import StatusLine
from py_vision_free.widgets.msgbox import PERMISSION_ALLOW, PERMISSION_DENY, build_permission_box

from .chat_view import ChatViews
from ai_runtime_rex.appkit.engine_child import ChildLauncher, EngineChild, EngineSettings, backend_label
from .launch import KIKO_HINT

ALLOW_ONCE, ALLOW_SESSION, DENY = "allow_once", "allow_always", "deny"
PERMISSION_BUTTONS = [("~D~eny", PERMISSION_DENY), ("Allow ~o~nce", PERMISSION_ALLOW),
                      ("Allow for ~s~ession", Command.OK)]
# "Allow for session" is the toolkit's Command.OK: the box has no button of its own for it. That is safe only because
# the box is built with default_command=None (a msgbox): Enter / Space never fall through to OK, so a session-wide
# allow needs a deliberate click or the hot key. Keep it so; anything not listed in ANSWERS is a deny.
ANSWERS = {PERMISSION_ALLOW: ALLOW_ONCE, Command.OK: ALLOW_SESSION}  # everything else is a deny
STATE_WIDTH = 14
SUMMARY_KEYS = ("command", "path", "file_path", "pattern", "query", "url", "operation")
DETAIL_LINES = 14
DOWN = "engine down"
SLASH_HELP = "commands: /exit  /reset"


def tool_summary(args: Any, limit: int = 70) -> str:
    """One short line that says what a tool call does (the first useful argument)."""
    if not isinstance(args, dict) or not args:
        return ""
    value = next((args[k] for k in SUMMARY_KEYS if isinstance(args.get(k), str)), None)
    if value is None:
        value = next(iter(args.values()))
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def permission_text(ev: dict, width: int) -> tuple[str, str]:
    """(dialog text, title) for a ``permission`` event, lines cut to WIDTH."""
    def cut(s: str) -> str:
        return s if len(s) <= width else s[: width - 1] + "…"

    lines = [cut(f"Tool     {ev.get('tool', '?')}" + (f"  ({ev['kind']})" if ev.get("kind") else ""))]
    why = ev.get("reason") or ev.get("rule")
    if why:
        lines.append(cut(f"Why      {why}"))
    lines += ["", cut(str(ev.get("summary") or ""))]
    detail = [ln for ln in str(ev.get("detail") or "").replace("\r", "").split("\n")]
    shown = detail[:DETAIL_LINES]
    lines += [cut(ln.replace("\t", "    ")) for ln in shown]
    if len(detail) > len(shown):
        lines.append(f"... {len(detail) - len(shown)} more lines")
    return "\n".join(lines), f"rex asks: {ev.get('tool', 'tool')}"


class ChatController:
    """Chat state and wiring (``launcher``: a ``ChildLauncher``; tests give one with a fake engine)."""

    def __init__(self, app: Any, views: ChatViews, status: StatusLine, launcher: ChildLauncher) -> None:
        self.app, self.views, self.status, self.launcher = app, views, status, launcher
        self.transcript, self.prompt = views.transcript, views.prompt
        self.engine: Optional[EngineChild] = None
        self.settings: Optional[EngineSettings] = None
        self.busy = self.stopping = self._closed = False
        self.model = ""
        self._events: collections.deque[dict] = collections.deque()
        self._perms: collections.deque[dict] = collections.deque()
        self._perm_open = False
        self._assistant: Optional[int] = None  # id of the open assistant entry
        self._tool: Optional[tuple[int, str, str]] = None  # (entry id, name, summary) of the running tool
        self._streamed = False
        self._queued: Optional[tuple[int, str]] = None  # (entry id, text) of the message waiting for the turn
        self._turn_start = 0.0
        views.prompt.on_submit = self.submit
        views.prompt.on_stop = self.stop
        for name, text in (("ctx", "ctx --%"), ("backend", ""), ("model", "")):  # the order on the status line
            self._set_segment(name, text)
        self._set_state("starting")

    # ---- start and end -------------------------------------------------------------------

    def start(self) -> None:
        """Start the engine on a worker thread (resolving the settings runs a child)."""
        self.app.every(1.0, self._tick)
        threading.Thread(target=self._boot, daemon=True, name="rex-chat-boot").start()

    def _boot(self) -> None:
        try:
            settings = self.launcher.settings()
            self.app.post(lambda: self._on_settings(settings))
            ok, detail = self.launcher.probe(settings)
            self.app.post(lambda: self._on_probe(ok, detail, settings))
            child = self.launcher.make(settings, self._on_event, self._on_exit)
            child.start()
        except Exception as exc:  # the UI must survive any start failure; the reason goes to the transcript
            msg = f"could not start the engine: {type(exc).__name__}: {exc}"  # ``exc`` is gone after this block
            self.app.post(lambda: self._engine_gone(msg))
            return
        self.engine = child
        if self._closed:
            child.close(0.2)

    def close(self) -> None:
        """Stop the child (once the loop ended); safe to call twice."""
        self._closed = True
        if self.engine is not None:
            self.engine.close()

    # ---- engine events (reader thread -> UI thread) ----------------------------------------

    def _on_event(self, ev: dict) -> None:
        self._events.append(ev)
        self.app.post_once("rex-chat-events", self._drain)

    def _on_exit(self, code: int, stderr: str) -> None:
        tail = f": {stderr.splitlines()[-1]}" if stderr else ""
        self.app.post(lambda: self._engine_gone(f"the engine stopped (exit code {code}){tail}"))

    def _drain(self) -> None:
        while self._events:
            ev = self._events.popleft()
            handler = getattr(self, "_ev_" + str(ev.get("type")), None)
            if handler is not None:
                handler(ev)

    def _ev_ready(self, ev: dict) -> None:
        self._set_model(str(ev.get("model") or self.model))
        self._set_state("idle")

    def _ev_token(self, ev: dict) -> None:
        text = str(ev.get("text") or "")
        if not text:
            return
        if self._assistant is None:
            self._assistant = self.transcript.append_entry("assistant", header="rex")
        self._streamed = True
        self.transcript.append_text(self._assistant, text)

    def _ev_tool_start(self, ev: dict) -> None:
        self._assistant = None
        name, args = str(ev.get("name") or "tool"), ev.get("args") or {}
        summary = tool_summary(args)
        body = json.dumps(args, ensure_ascii=False, indent=1)[:2000] if args else ""
        eid = self.transcript.append_entry("tool", text=body, header=f"{name}  {summary}  running")
        self._tool = (eid, name, summary)

    def _ev_tool_end(self, ev: dict) -> None:
        if self._tool is None:
            return
        eid, name, summary = self._tool
        self._tool = None
        verdict = "ok" if ev.get("ok") else "FAILED" + (f": {ev['error']}" if ev.get("error") else "")
        self.transcript.update_entry(eid, header=f"{name}  {summary}  {verdict}")

    def _ev_final(self, ev: dict) -> None:
        text = str(ev.get("text") or "")
        if not self._streamed and text:
            self._assistant = self.transcript.append_entry("assistant", text=text, header="rex")
        if self.stopping:
            self._notice("stopped")
        self._end_turn()

    def _ev_error(self, ev: dict) -> None:
        # only ``final`` (or the engine's death) ends a turn: the bridge also sends ``error`` for a late permission
        # answer or bad input while a chat runs, and ends a failed chat with ``final`` itself
        self._notice("error: " + str(ev.get("message") or "unknown error"))

    def _ev_context(self, ev: dict) -> None:
        percent = ev.get("percent")
        if isinstance(percent, (int, float)):
            role = "status.error" if percent >= 95 else "status.warn" if percent >= 80 else "status"
            self._set_segment("ctx", f"ctx {int(percent)}%", role)
        if ev.get("model"):
            self._set_model(str(ev["model"]))

    def _ev_model_ok(self, ev: dict) -> None:
        self._set_model(str(ev.get("model") or self.model))
        self._notice(f"model: {self.model}")

    def _ev_reset_ok(self, ev: dict) -> None:
        self._notice("conversation reset")

    def _ev_permission(self, ev: dict) -> None:
        self._perms.append(ev)
        self.app.post(self._ask_permissions)

    # ---- permission questions ---------------------------------------------------------------

    def _ask_permissions(self) -> None:
        if self._perm_open:
            return  # the open dialog's loop picks the next question up
        self._perm_open = True
        try:
            while self._perms:
                ev = self._perms.popleft()
                self._set_state("asking")
                answer = DENY if self._closed else self._run_dialog(ev)
                if self.engine is not None:
                    self.engine.send({"type": "permission_reply", "id": ev.get("id"), "decision": answer})
        finally:
            self._perm_open = False
            self._set_state("stopping" if self.stopping else "thinking" if self.busy else "idle")

    def _run_dialog(self, ev: dict) -> str:
        width = max(20, self.app.screen.width - 10)
        text, title = permission_text(ev, width)
        dialog = build_permission_box(self.app.screen.width, self.app.screen.height, text, title,
                                      PERMISSION_BUTTONS)
        return ANSWERS.get(self.app.exec_view(dialog), DENY)

    # ---- user actions (UI thread) -------------------------------------------------------------

    def submit(self, text: str) -> None:
        """Enter in the prompt: a slash command, a message, or (busy) the queued message."""
        text = text.strip()
        if text.startswith("/"):
            self._slash(text)
        elif self.engine is None or not self.engine.alive:
            self.prompt.set_text(text)
            self._notice("the engine is not running" if self.engine else "the engine is still starting; try again")
        elif self.busy:
            self._queue(text)
        else:
            self._send_chat(text)

    def _queue(self, text: str) -> None:
        if self._queued is not None:
            self.transcript.update_entry(self._queued[0], text=text)
            self._queued = (self._queued[0], text)
        else:
            eid = self.transcript.append_entry("user", text=text, header="you (queued)")
            self._queued = (eid, text)

    def _send_chat(self, text: str, entry: Optional[int] = None) -> None:
        if entry is None:
            self.transcript.append_entry("user", text=text, header="you")
        else:
            self.transcript.update_entry(entry, header="you")
        self.busy, self.stopping, self._streamed, self._assistant = True, False, False, None
        self._turn_start = self.app.clock()
        self._set_state("thinking")
        if not (self.engine and self.engine.send({"type": "chat", "text": text})):
            self._notice("could not reach the engine")
            self._end_turn()

    def stop(self) -> None:
        """Esc / Ctrl+C / Chat > Stop: interrupt the running turn."""
        if not self.busy or self.engine is None:
            return
        self.stopping = True
        self.engine.send({"type": "stop"})
        self._set_state("stopping")
        if self._queued is not None:  # the waiting message goes back to the prompt
            eid, text = self._queued
            self._queued = None
            self.transcript.update_entry(eid, header="you (not sent)")
            self.prompt.set_text(text)

    def reset(self) -> None:
        """Chat > Reset, /reset: forget the conversation (the transcript stays)."""
        if self.busy:
            self._notice("stop the running turn first")
        elif self.engine is None or not self.engine.send({"type": "reset"}):
            self._notice("the engine is not running")

    def _slash(self, text: str) -> None:
        word = text.split()[0].lower()
        if word in ("/exit", "/quit"):
            self.app.handle_own_command(command_event(Command.QUIT))  # the child is stopped by ``close``
        elif word == "/reset":
            self.reset()
        else:
            self._notice(f"unknown command {word}; {SLASH_HELP}")

    # ---- turn end, notices, state ---------------------------------------------------------------

    def _end_turn(self) -> None:
        self.busy = self.stopping = False
        self._assistant = self._tool = None
        self._set_state("idle")
        if self._queued is not None and not self._perm_open:
            eid, text = self._queued
            self._queued = None
            self._send_chat(text, eid)

    def _notice(self, text: str) -> None:
        self.transcript.append_entry("notice", text=text)

    def _on_settings(self, settings: EngineSettings) -> None:
        self.settings = settings
        self._set_model(settings.model)
        self.views.window.title = f"Chat - {settings.workspace}"
        self.views.window.draw_view()

    def _on_probe(self, ok: bool, detail: str, settings: EngineSettings) -> None:
        label = backend_label(settings.base_url)
        self._set_segment("backend", [("● ", "status.ok" if ok else "status.error"), (label, "status")])
        if not ok:
            self._notice(f"the backend is not reachable ({detail}); {KIKO_HINT}")

    def _engine_gone(self, why: str) -> None:
        if self._closed:
            return
        self._notice(why)
        self.busy = self.stopping = False
        self._set_state(DOWN, "status.error")

    def _tick(self) -> None:
        if self.busy and not self._perm_open and not self.stopping:
            self._set_state(f"thinking {int(self.app.clock() - self._turn_start)}s")

    def _set_model(self, model: str) -> None:
        if model and model != self.model:
            self.model = model
            self._set_segment("model", model)

    def _set_state(self, text: str, role: str = "status.busy") -> None:
        self._set_segment("state", text.ljust(STATE_WIDTH), "status" if text == "idle" else role)

    def _set_segment(self, name: str, text: Any, role: str = "status") -> None:
        self.status.set_segment(name, text, role, priority={"state": 4, "ctx": 3, "backend": 2, "model": 1}[name])
