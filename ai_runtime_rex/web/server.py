# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""HTTP server of ``rex web``: sessions (one rex child per page) and the server object. Binds 127.0.0.1 only.
The request handler (routes, gates, API, event stream) is in :mod:`ai_runtime_rex.web.routes`.

Safety gates (every request):
- Host must be exactly 127.0.0.1:<port> or localhost:<port> (no DNS rebinding);
- an Origin header, when sent, must be this server's own;
- login: the start link carries a ONE-TIME CODE in the URL fragment (`/#c=<code>`, 120 s, single use; a fragment is
  never sent to a server or written to a log). The page posts it to `/api/login` and gets the token (kept in
  sessionStorage, per origin incl. port, so a reload survives) plus an HttpOnly SameSite=Strict cookie that holds a
  separate random secret, not the token; the cookie never returns the token. The page itself holds no secret;
- POST routes need the token in the X-Rex-Token header (a page on another local port cannot set it without a
  CORS preflight, which is never answered);
- GET routes that a browser loads by itself (event stream, images) accept the cookie secret or the token header.
  The cookie unlocks nothing else. A fresh start link: press Enter in the console of ``rex web``.

One rex process per browser session: the page asks for a session id (POST /api/start) and gets its own rex.
A session whose page has been gone for SESSION_IDLE seconds is closed.
"""
import hmac
import json
import logging
import os
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.request
from collections import deque
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from ai_runtime_rex.web.render import Renderer, find_merman
from ai_runtime_rex.web.rexproc import Child, RexError, RexProcess, build_command

log = logging.getLogger("rex.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
LANG_DIR = Path(__file__).resolve().parent / "lang"
STATIC = {
    "app.js": "text/javascript; charset=utf-8",
    "markdown.js": "text/javascript; charset=utf-8",
    "cards.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "rex-web.svg": "image/svg+xml",
    "rex-web-32.png": "image/png",
    "rex-web-128.png": "image/png",
    "favicon.ico": "image/x-icon",
}
MAX_BODY = 1024 * 1024
MAX_TEXT = 200_000
MAX_EVENTS = 20_000          # events kept per session for a reconnecting page
MAX_EVENT_BYTES = 32 * 1024 * 1024   # ... and at most this many bytes of them (a final answer can be 4 MB)
HEARTBEAT = 15.0             # seconds between SSE keep-alive comments
SESSION_IDLE = 120.0         # a session without a connected page for this long is closed
MAX_SESSIONS = 8
CODE_TTL = 120               # seconds a one-time login code is valid
MODELS_TIMEOUT = 8
MODELS_MAX = 2 * 1024 * 1024
NO_ENGINE = "no container engine found (docker/podman); start rex web with --local-tools or install one"
DECISIONS = ("allow_once", "allow_always", "allow_always_folder", "deny")

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _eq(a: Any, b: Any) -> bool:
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(a.encode(), b.encode())


def _has_engine() -> bool:
    return any(shutil.which(n) for n in ("docker", "podman"))


def _engine_missing(error: Any) -> bool:
    """A tool error that comes from a container engine that is not installed (not a failing command)."""
    return isinstance(error, str) and "container engine call failed" in error and not _has_engine()


def engine_warning(cfg: Any) -> Optional[str]:
    """A start-up warning when tools would need a container engine that is not on PATH."""
    return None if cfg.local_tools or _has_engine() else "warning: " + NO_ENGINE


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A gateway that answers with a redirect is an error: the API key must not be sent anywhere else."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any,  # type: ignore[override]
                         newurl: str) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class Session:
    """One page = one rex process plus the list of events the page has not necessarily seen yet."""

    def __init__(self, sid: str) -> None:
        self.sid = sid
        self.rex: Optional[RexProcess] = None
        self.workspace = ""
        self.model = ""
        self.endpoint = ""
        self.busy = False
        self.ready = False                      # rex said "ready" (the process alone being alive is not enough)
        self.pending: set[str] = set()          # permission ids rex asked and nobody answered yet
        self.deny_only: set[str] = set()        # pending ids whose command is longer than the card shows
        self.events: deque[tuple[int, dict[str, Any], int]] = deque()         # (seq, event, size in bytes)
        self.event_bytes = 0
        self.seq = 0
        self.cond = threading.Condition()
        self.clients = 0
        self.last_seen = time.monotonic()
        self.closed = False
        self.gen = 0                  # rex generation: events of a replaced rex are dropped
        self.life = threading.Lock()  # start / stop / close run one at a time

    # --- events -----------------------------------------------------------------------------------------
    def state_event(self) -> dict[str, Any]:
        """What a page that (re)connects must know even when the old events were dropped from the buffer."""
        rex = self.rex
        return {"type": "web", "kind": "state", "running": bool(rex and rex.running), "ready": self.ready, "busy": self.busy,
                "model": self.model, "workspace": self.workspace, "endpoint": self.endpoint}

    def push(self, event: dict[str, Any]) -> None:
        if event.get("type") == "tool_end" and _engine_missing(event.get("error")):   # PATH lookup: not under the lock
            event = dict(event, error=NO_ENGINE)
        with self.cond:
            t = event.get("type")
            if t == "permission" and isinstance(event.get("id"), str):
                self.pending.add(event["id"])
                if event.get("truncated") or event.get("deny_only"):
                    self.deny_only.add(event["id"])
            elif t in ("final", "error", "bye", "exit"):
                self.busy = False
            if t == "ready":
                self.ready = True
            elif t in ("bye", "exit"):
                self.ready = False
            if t in ("bye", "exit"):
                self.close_questions("ended")       # every window greys its open cards
            self.seq += 1
            size = len(json.dumps(event, ensure_ascii=False)) + 32
            self.events.append((self.seq, event, size))
            self.event_bytes += size
            while len(self.events) > 1 and (len(self.events) > MAX_EVENTS or self.event_bytes > MAX_EVENT_BYTES):
                self.event_bytes -= self.events.popleft()[2]
            self.cond.notify_all()

    def close_questions(self, decision: str = "ended") -> None:
        """Every open question is over (rex ended or restarted): tell every window with ``permission_done``."""
        with self.cond:
            ids, self.pending = sorted(self.pending), set()
            self.deny_only.clear()
            for pid in ids:
                self.push({"type": "permission_done", "id": pid, "decision": decision})

    def since(self, seq: int, timeout: float) -> list[tuple[int, dict[str, Any]]]:
        with self.cond:
            if self.seq <= seq and not self.closed:
                self.cond.wait(timeout)
            out = []
            for s, e, _ in reversed(self.events):     # newest first: stop at the first one already seen
                if s <= seq:
                    break
                if e.get("type") == "permission" and e.get("id") not in self.pending:
                    continue                          # answered or gone: never replayed (a reload shows no dead card)
                out.append((s, e))
            out.reverse()
            return out

    def note(self, kind: str, **fields: Any) -> None:
        """A rex web event (not from rex)."""
        self.push(dict({"type": "web", "kind": kind}, **fields))

    # --- rex ----------------------------------------------------------------------------------------------
    def start(self, cfg: Any, endpoint: str, model: str, workspace: str,
              opts: Optional[dict[str, Any]] = None) -> None:
        """(Re)start rex. ``opts``: ``rex_root`` (folder that holds ``runtime``; tests), ``session``,
        ``continue_last``."""
        opts = opts or {}
        child = Child(workspace, endpoint, model, opts.get("session"), bool(opts.get("continue_last")),
                      opts.get("rex_root"))
        argv, env, root = build_command(cfg, child)
        cwd = argv[argv.index("--cwd") + 1]
        with self.life:
            if self.closed:
                raise RexError("session closed")
            self.gen += 1             # first: the old rex's last events (exit) are dropped
            gen = self.gen
            self._stop()
            with self.cond:
                self.busy = False
                self.ready = False
                self.close_questions("ended")
            flag = argv.index("--base-url") + 1 if "--base-url" in argv else 0
            self.endpoint, self.model, self.workspace = (argv[flag] if flag else ""), model.strip(), cwd
            log.info("session %s: rex start in %s", self.sid[:6], cwd)
            self.note("starting", workspace=cwd, model=self.model, endpoint=self.endpoint)
            self.rex = RexProcess(argv, env, root, lambda event: self._from_rex(event, gen))

    def _from_rex(self, event: dict[str, Any], gen: int) -> None:
        if gen == self.gen:
            self.push(event)

    def send(self, obj: dict[str, Any]) -> bool:
        rex = self.rex
        return bool(rex and rex.send(obj))

    def chat(self, text: str) -> Optional[str]:
        with self.cond:
            if self.busy:
                return "busy"
            if not (self.rex and self.rex.running):
                return "not running"
            self.busy = True
        self.note("chat", text=text)       # before rex can answer: every window (and a reload) shows the turn and its busy state
        if not self.send({"type": "chat", "text": text}):
            with self.cond:
                self.busy = False
            self.push({"type": "error", "message": "rex is not running"})      # ends the turn in every window
            return "not running"
        return None

    def reply(self, pid: Any, decision: Any) -> Optional[str]:
        """Answer one permission question exactly once. Returns an error text or None."""
        if decision not in DECISIONS:
            decision = "deny"
        with self.cond:
            if not isinstance(pid, str) or pid not in self.pending:
                return "no such question"
            if pid in self.deny_only and decision != "deny":
                return "the command is longer than the card shows: only Deny is possible"
            self.pending.discard(pid)
            self.deny_only.discard(pid)
        if not self.send({"type": "permission_reply", "id": pid, "decision": decision}):
            self.push({"type": "permission_done", "id": pid, "decision": "ended"})   # rex is gone: close the card
            return "not running"
        self.push({"type": "permission_done", "id": pid, "decision": decision})   # every window closes its card
        return None

    def stop(self) -> None:
        with self.life:
            self._stop()

    def _stop(self) -> None:
        rex, self.rex = self.rex, None
        if rex is not None:
            for pid in list(self.pending):     # rex denies them anyway when stdin closes; say it explicitly
                rex.send({"type": "permission_reply", "id": pid, "decision": "deny"})
            rex.stop()

    def close(self) -> None:
        with self.life:
            self.closed = True        # no start can follow
            self._stop()
        with self.cond:
            self.cond.notify_all()


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = (os.name != "nt")

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, cfg: Any, token: Optional[str] = None, merman: Optional[str] = "auto",
                 rex_root: Optional[str] = None) -> None:
        from ai_runtime_rex.web.routes import Handler
        super().__init__(("127.0.0.1", cfg.port), Handler)
        self.rex_root = rex_root      # None: the rex install folder (tests point it at a fake rex)
        self.cfg = cfg
        self.token = token or secrets.token_urlsafe(32)
        self.port = self.server_address[1]
        self.hosts = {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}
        self.origins = {"http://" + h for h in self.hosts}
        self.cookie = "rexweb_%d" % self.port
        self.cookie_secret = secrets.token_urlsafe(32)   # what the cookie holds: opens events and images only
        self.codes: dict[str, float] = {}                # one-time login codes -> expiry (time.monotonic)
        self.merman = find_merman() if merman == "auto" else merman
        self.renderer = Renderer(self.merman)
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        self.stopping = False

    def new_code(self) -> str:
        """A fresh one-time login code, valid for CODE_TTL seconds."""
        code = secrets.token_urlsafe(24)
        with self.lock:
            now = time.monotonic()
            self.codes = {c: t for c, t in self.codes.items() if t > now}     # expired ones go
            self.codes[code] = now + CODE_TTL
        return code

    def use_code(self, code: Any, now: Optional[float] = None) -> bool:
        """True once for a live code (it is spent at once); False for anything else."""
        if not isinstance(code, str) or not code:
            return False
        now = time.monotonic() if now is None else now
        with self.lock:
            expiry = self.codes.pop(code, None)
        return expiry is not None and expiry > now

    def start_link(self) -> str:
        """The link to open: the page address with a new one-time code in the fragment."""
        return "http://127.0.0.1:%d/#c=%s" % (self.port, self.new_code())

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            log.info("client went away")
        else:
            log.error("request failed: %s", type(exc).__name__)

    def session(self, sid: Any) -> Optional["Session"]:
        with self.lock:
            return self.sessions.get(sid) if isinstance(sid, str) else None

    def new_session(self) -> Optional["Session"]:
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                return None
            ses = Session(secrets.token_urlsafe(16))
            self.sessions[ses.sid] = ses
            return ses

    def drop(self, sid: Any) -> None:
        if not isinstance(sid, str):
            return
        with self.lock:
            ses = self.sessions.pop(sid, None)
        if ses:
            ses.close()

    def reap(self, idle: Optional[float] = None, now: Optional[float] = None) -> list[str]:
        """Close sessions whose page has been gone for `idle` seconds. Returns the closed ids.
        `now` is the clock reading (time.monotonic by default); tests pass it in."""
        idle = SESSION_IDLE if idle is None else idle
        now = time.monotonic() if now is None else now
        with self.lock:
            gone = [s.sid for s in self.sessions.values() if s.clients == 0 and now - s.last_seen > idle]
        for sid in gone:
            log.info("session %s: no page for %.0f s, closing", sid[:6], idle)
            self.drop(sid)
        return gone

    def watch(self, every: float = 5.0) -> None:
        def run() -> None:
            while not self.stopping:
                time.sleep(every)
                self.reap()
        threading.Thread(target=run, daemon=True).start()

    def close_all(self) -> None:
        self.stopping = True
        with self.lock:
            sids = list(self.sessions)
        ts = [threading.Thread(target=self.drop, args=(sid,)) for sid in sids]   # each stop may wait a few seconds
        for t in ts:
            t.start()
        for t in ts:
            t.join()


def sse_frame(seq: int, event: dict[str, Any]) -> bytes:
    """One SSE message. JSON never contains a raw newline, so one data: line is enough."""
    return b"id: %d\ndata: %s\n\n" % (seq, json.dumps(event, ensure_ascii=False).encode("utf-8"))


def parse_models(data: Any) -> list[str]:
    """Model ids from an OpenAI-style /v1/models answer ({"data": [{"id": ...}]}), sorted, unique."""
    items = data.get("data") if isinstance(data, dict) else data
    out = set()
    if isinstance(items, list):
        for it in items:
            mid = it.get("id") if isinstance(it, dict) else it
            if isinstance(mid, str) and mid.strip() and len(mid) <= 200:
                out.add(mid.strip())
    return sorted(out)
