# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Request handler of ``rex web``: gates, page, static files, API and the event stream (SSE).

Safety gates (every request):
- Host must be exactly 127.0.0.1:<port> or localhost:<port> (no DNS rebinding);
- an Origin header, when sent, must be this server's own;
- ``Transfer-Encoding`` is refused (411); bodies are JSON objects of at most MAX_BODY bytes;
- login (S5): the start link carries a one-time code in the URL fragment (`/#c=<code>`, 120 s, single use). The page
  (public, no secret in it) posts it to `/api/login` and gets the token for its memory plus an HttpOnly
  SameSite=Strict cookie holding a separate random secret, not the token. The page keeps the token in sessionStorage
  (per origin incl. port) so a reload survives; the cookie never returns the token (cookies ignore the port).
  Neither the code nor the token is ever logged;
- POST routes need the token in the X-Rex-Token header (a page on another local port cannot set it without a
  CORS preflight, which is never answered);
- GET routes that a browser loads by itself (event stream, images) accept the cookie secret or the token header.
  The cookie unlocks nothing else (and the login POST, which answers with the token only to a page of this origin:
  Host and Origin are checked first)

Nothing here decides a permission: a page's answer is passed to its rex once (``Session.reply``).
"""
import json
import logging
import os
import time
import urllib.error
import urllib.request
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from typing import Any, Optional

from ai_runtime_rex.web import __version__, confine
from ai_runtime_rex.web.render import MAX_SOURCE, RenderError
from ai_runtime_rex.web.rexproc import RexError, check_endpoint, models_key
from ai_runtime_rex.web.server import (CSP, HEARTBEAT, LANG_DIR, MAX_BODY, MAX_TEXT, MODELS_MAX, MODELS_TIMEOUT,
                                       STATIC, STATIC_DIR, _OPENER, Session, WebServer, _eq, parse_models,
                                       sse_frame)

log = logging.getLogger("rex.web")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "rex-web"
    timeout = 60                  # a client that stops sending (slow loris) is dropped; the event stream only writes
    server: WebServer

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug("%s %s", self.address_string(), (fmt % args).split("?")[0])

    # --- helpers --------------------------------------------------------------------------------------------
    def _headers(self, status: int, ctype: str, length: Optional[int] = None,
                 extra: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)

    def _reply(self, status: int, body: Any = b"", ctype: str = "text/plain; charset=utf-8",
               extra: Optional[dict[str, str]] = None, close: bool = False) -> None:
        if isinstance(body, (dict, list)):
            body, ctype = json.dumps(body).encode(), "application/json"
        elif isinstance(body, str):
            body = body.encode()
        self._headers(status, ctype, len(body), extra)
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _body(self) -> Optional[dict[str, Any]]:
        """The JSON object of a POST body, or None (a reply was sent)."""
        self._body_read = True
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self._reply(413, "too large", close=True)
            return None
        try:
            data = json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self._reply(400, {"error": "bad json"})
            return None
        return data

    def _cookie_token(self) -> Optional[str]:
        try:
            c = SimpleCookie(self.headers.get("Cookie") or "")
        except CookieError:
            return None
        name = self.server.cookie
        return c[name].value if name in c else None

    def _header_ok(self) -> bool:
        return _eq(self.headers.get("X-Rex-Token", ""), self.server.token)

    def _cookie_ok(self) -> bool:
        return _eq(self._cookie_token(), self.server.cookie_secret)

    # --- routing -----------------------------------------------------------------------------------------------
    def do_GET(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")

    def _route(self, method: str) -> None:
        self._body_read = method != "POST"
        try:
            self._route_inner(method)
        finally:
            if not self._body_read:
                self.close_connection = True

    def _route_inner(self, method: str) -> None:
        srv = self.server
        if self.headers.get("Transfer-Encoding") is not None:
            return self._reply(411, "length required", close=True)
        if self.headers.get("Host") not in srv.hosts:
            return self._reply(403, "forbidden", close=True)
        origin = self.headers.get("Origin")
        if origin is not None and origin not in srv.origins:
            return self._reply(403, "forbidden", close=True)
        url = urlsplit(self.path)
        path = url.path
        self.query = parse_qs(url.query)
        if method == "GET" and path == "/":
            return self._page()
        if method == "GET" and path.startswith("/static/"):
            name = path[len("/static/"):]
            if name in STATIC:
                return self._file(STATIC_DIR / name, STATIC[name])
        if method == "GET" and path.startswith("/lang/"):
            code = path[len("/lang/"):].removesuffix(".json")
            if code in ("en", "bg", "de", "fr", "ru", "zh"):
                return self._file(LANG_DIR / (code + ".json"), "application/json")
        if method == "GET" and path == "/favicon.ico":
            return self._file(STATIC_DIR / "favicon.ico", STATIC["favicon.ico"])
        if path.startswith("/api/"):
            return self._api(method, path[len("/api/"):])
        self._reply(404, "not found")

    def _q(self, name: str) -> Optional[str]:
        v = self.query.get(name)
        return v[0] if v else None

    def _file(self, path: Path, ctype: str) -> None:
        try:
            self._reply(200, path.read_bytes(), ctype)
        except OSError:
            self._reply(404, "not found")

    def _page(self) -> None:
        """The page: public, it holds no secret (the login code is in the address fragment, never sent here)."""
        try:
            page = (STATIC_DIR / "index.html").read_bytes()
        except OSError:
            return self._reply(500, "page missing")
        return self._reply(200, page, "text/html; charset=utf-8")

    def _login(self) -> None:
        """{code} -> {token}: a live one-time code only; sets the cookie (events and images). The cookie never yields
        the token: cookies ignore the port, so another local server could replay it."""
        data = self._body()
        if data is None:
            return
        srv = self.server
        if not srv.use_code(data.get("code")):
            return self._reply(403, {"error": "login refused: open the start link again"}, close=True)
        cookie = "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (srv.cookie, srv.cookie_secret)
        return self._reply(200, {"token": srv.token}, extra={"Set-Cookie": cookie})

    # --- API -----------------------------------------------------------------------------------------------------
    def _api(self, method: str, route: str) -> None:
        if method == "POST" and route == "login":
            return self._login()
        if method == "GET" and route in ("events", "image"):
            if not (self._header_ok() or self._cookie_ok()):
                return self._reply(403, "forbidden", close=True)
            return self._events() if route == "events" else self._image()
        if not self._header_ok():
            return self._reply(403, "forbidden", close=True)
        if method == "GET" and route == "state":
            return self._state()
        if method == "GET" and route == "models":
            return self._models()
        if method == "POST":
            fn = {
                "start": self._start, "chat": self._chat, "stop": self._stop, "reset": self._reset,
                "model": self._model, "permission": self._permission, "close": self._close,
                "render": self._render,
            }.get(route)
            if fn:
                return fn()
        return self._reply(404, "not found")

    def _state(self) -> None:
        cfg = self.server.cfg
        return self._reply(200, {
            "version": __version__, "endpoint": cfg.endpoint, "model": cfg.model, "workspace": cfg.workspace,
            "language": cfg.language, "local_tools": cfg.local_tools, "skip_permissions": cfg.skip_permissions, "merman": bool(self.server.merman),
            "config": cfg.source,
        })

    def _models(self) -> None:
        """Model names from <endpoint>/v1/models, fetched here so the page needs no access to the gateway."""
        try:
            endpoint = check_endpoint(self._q("endpoint") or self.server.cfg.endpoint or None)
        except RexError as exc:
            return self._reply(200, {"models": [], "error": str(exc)})
        req = urllib.request.Request(endpoint + "/v1/models", headers={"Accept": "application/json"})
        key = models_key(endpoint, os.environ)
        if key:
            req.add_header("Authorization", "Bearer " + key)
        try:
            with _OPENER.open(req, timeout=MODELS_TIMEOUT) as r:
                data = json.loads(r.read(MODELS_MAX + 1)[:MODELS_MAX])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return self._reply(200, {"models": [], "error": "models not available: %s" % type(exc).__name__})
        return self._reply(200, {"models": parse_models(data)})

    def _ses(self, data: dict[str, Any]) -> Optional[Session]:
        ses = self.server.session(data.get("sid"))
        if ses is None:
            self._reply(404, {"error": "no such session"})
        return ses

    def _start(self) -> None:
        """Start (or restart) rex for a page: {sid?, endpoint, model, workspace} -> {sid}."""
        srv = self.server
        data = self._body()
        if data is None:
            return
        ses = srv.session(data.get("sid")) if data.get("sid") else None
        fresh = ses is None
        if ses is None:
            ses = srv.new_session()
            if ses is None:
                return self._reply(503, {"error": "too many sessions"})
        try:
            ses.start(srv.cfg, str(data.get("endpoint") or ""), str(data.get("model") or ""),
                      str(data.get("workspace") or ""),
                      {"rex_root": srv.rex_root, "session": data.get("session") or None,
                       "continue_last": data.get("continue") is True})
        except RexError as exc:
            ses.note("failed", message=str(exc))
            if fresh:
                srv.drop(ses.sid)     # a new session that never ran keeps no slot (review L3)
            return self._reply(400, {"sid": ses.sid, "error": str(exc)})
        return self._reply(200, {"sid": ses.sid, "workspace": ses.workspace})

    def _chat(self) -> None:
        data = self._body()
        if data is None:
            return
        ses = self._ses(data)
        if ses is None:
            return
        text = data.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
            return self._reply(400, {"error": "bad text"})
        err = ses.chat(text)
        if err:
            return self._reply(409, {"error": err})
        return self._reply(200, {"ok": True})

    def _simple(self, message: dict[str, Any]) -> None:
        data = self._body()
        if data is None:
            return
        ses = self._ses(data)
        if ses is None:
            return
        ok = ses.send(message)
        return self._reply(200 if ok else 409, {"ok": ok})

    def _stop(self) -> None:
        return self._simple({"type": "stop"})

    def _reset(self) -> None:
        return self._simple({"type": "reset"})

    def _model(self) -> None:
        data = self._body()
        if data is None:
            return
        ses = self._ses(data)
        if ses is None:
            return
        model = data.get("model")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            return self._reply(400, {"error": "bad model"})
        ses.model = model.strip()
        ok = ses.send({"type": "model", "model": ses.model})
        return self._reply(200 if ok else 409, {"ok": ok})

    def _permission(self) -> None:
        data = self._body()
        if data is None:
            return
        ses = self._ses(data)
        if ses is None:
            return
        err = ses.reply(data.get("id"), data.get("decision"))
        if err:
            return self._reply(409, {"error": err})
        return self._reply(200, {"ok": True})

    def _close(self) -> None:
        data = self._body()
        if data is None:
            return
        self.server.drop(data.get("sid"))
        return self._reply(200, {"ok": True})

    def _render(self) -> None:
        data = self._body()
        if data is None:
            return
        src = data.get("source")
        if not isinstance(src, str) or len(src) > MAX_SOURCE:
            return self._reply(400, {"error": "bad source"})
        try:
            return self._reply(200, {"svg": self.server.renderer.render(src)})
        except RenderError as exc:
            return self._reply(200, {"error": str(exc)})

    def _image(self) -> None:
        ses = self.server.session(self._q("sid"))
        if ses is None or not ses.workspace:
            return self._reply(404, "not found")
        path = confine.resolve_image(ses.workspace, self._q("path"))
        if path is None:
            return self._reply(404, "not found")
        try:
            body = path.read_bytes()
        except OSError:
            return self._reply(404, "not found")
        ctype = confine.IMAGE_TYPES[path.suffix.lower()]
        # an SVG opened directly must not run scripts
        return self._reply(200, body, ctype, extra={"Content-Security-Policy": "sandbox"})

    # --- event stream ---------------------------------------------------------------------------------------------
    def _events(self) -> None:
        srv = self.server
        ses = srv.session(self._q("sid"))
        if ses is None:
            return self._reply(404, "no such session")
        try:
            since = int(self.headers.get("Last-Event-ID") or self._q("since") or 0)
        except ValueError:
            since = 0
        self._headers(200, "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        with ses.cond:
            ses.clients += 1
        try:
            # first the live state (no id: it is not part of the replay numbering), then the buffered events
            self.wfile.write(b"data: %s\n\n" % json.dumps(ses.state_event(), ensure_ascii=False).encode("utf-8"))
            self.wfile.flush()
            while not ses.closed and not srv.stopping:
                batch = ses.since(since, HEARTBEAT)
                if not batch:
                    self.wfile.write(b": ping\n\n")
                for seq, event in batch:
                    self.wfile.write(sse_frame(seq, event))
                    since = seq
                self.wfile.flush()
                ses.last_seen = time.monotonic()
        except OSError:
            pass
        finally:
            with ses.cond:
                ses.clients -= 1
            ses.last_seen = time.monotonic()
