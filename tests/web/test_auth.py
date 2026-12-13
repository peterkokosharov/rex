# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""S5: login by a one-time code in the URL fragment, the cookie for reloads, and the gates around them."""
import http.client
import json
import logging
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from ai_runtime_rex.web.config import Config
from ai_runtime_rex.web.server import CODE_TTL, WebServer

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1] / "ai_runtime_rex" / "web"
TOKEN = "test-token-123"


@pytest.fixture
def srv(tmp_path):
    cfg = Config(port=0, python=sys.executable, workspace=str(tmp_path), endpoint="http://127.0.0.1:9", model="m1")
    s = WebServer(cfg, token=TOKEN, merman=None, rex_root=str(HERE / "fake_rex"))
    threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    yield s
    s.close_all()
    s.shutdown()
    s.server_close()


def request(s, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": host or "127.0.0.1:%d" % s.port}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = raw
    return r.status, r.headers, payload


def login(s, code=None, **kw):
    return request(s, "POST", "/api/login", {} if code is None else {"code": code}, **kw)


def test_a_code_logs_in_once_and_returns_the_token(srv):
    code = srv.new_code()
    status, headers, body = login(srv, code)
    assert status == 200 and body == {"token": TOKEN}
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
    assert TOKEN not in cookie and srv.cookie_secret in cookie        # the cookie is not the token
    assert login(srv, code)[0] == 403                                  # single use


def test_a_code_expires_after_120_seconds(srv):
    assert CODE_TTL == 120
    code = srv.new_code()
    assert srv.use_code(code, now=time.monotonic() + CODE_TTL + 1) is False
    code = srv.new_code()
    assert srv.use_code(code, now=time.monotonic() + CODE_TTL - 5) is True
    assert srv.use_code(code) is False                                 # and only once


def test_wrong_and_odd_codes_are_refused(srv):
    srv.new_code()
    for body in ({"code": "nope"}, {"code": ""}, {"code": 5}, {"code": None}, {"code": ["a"]}, {}):
        status = request(srv, "POST", "/api/login", body)[0]
        assert status == 403, body


def test_the_cookie_alone_logs_in_again_after_a_reload(srv):
    _, headers, _ = login(srv, srv.new_code())
    pair = headers["Set-Cookie"].split(";")[0]
    status, _, body = login(srv, None, headers={"Cookie": pair})
    assert status == 200 and body == {"token": TOKEN}
    assert login(srv, None, headers={"Cookie": "rexweb_%d=nope" % srv.port})[0] == 403
    assert login(srv)[0] == 403                                        # no code, no cookie


def test_only_the_login_post_and_two_gets_open_with_the_cookie(srv):
    _, headers, _ = login(srv, srv.new_code())
    pair = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    assert request(srv, "POST", "/api/start", {}, pair)[0] == 403
    assert request(srv, "POST", "/api/chat", {}, pair)[0] == 403
    assert request(srv, "GET", "/api/state", headers=pair)[0] == 403
    assert request(srv, "POST", "/api/start", {})[0] == 403            # no header at all
    assert request(srv, "POST", "/api/start", {}, {"X-Rex-Token": "wrong"})[0] == 403


def test_a_wrong_origin_or_host_refuses_the_login(srv):
    code = srv.new_code()
    assert login(srv, code, headers={"Origin": "http://127.0.0.1:1"})[0] == 403
    assert login(srv, code, host="evil.example:%d" % srv.port)[0] == 403
    assert login(srv, code, host="127.0.0.1")[0] == 403
    assert login(srv, code, headers={"Origin": "http://127.0.0.1:%d" % srv.port})[0] == 200   # the code was not spent


def test_transfer_encoding_is_refused(srv):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    c.putrequest("POST", "/api/login", skip_host=True)
    c.putheader("Host", "127.0.0.1:%d" % srv.port)
    c.putheader("Transfer-Encoding", "chunked")
    c.putheader("Content-Type", "application/json")
    c.endheaders()
    assert c.getresponse().status == 411
    c.close()


def test_the_page_is_public_and_holds_no_secret(srv):
    status, headers, page = request(srv, "GET", "/")
    assert status == 200 and "script-src 'self'" in headers["Content-Security-Policy"]
    assert TOKEN.encode() not in page and b"rex-token" not in page and b"__REX_TOKEN__" not in page
    assert "Set-Cookie" not in headers
    assert request(srv, "GET", "/?t=" + TOKEN)[1].get("Set-Cookie") is None      # the old ?t= link opens nothing
    assert request(srv, "GET", "/api/state?t=" + TOKEN)[0] == 403


def test_the_start_link_carries_a_fresh_code_in_the_fragment(srv):
    link = srv.start_link()
    m = re.fullmatch(r"http://127\.0\.0\.1:%d/#c=([A-Za-z0-9_-]{20,})" % srv.port, link)
    assert m and TOKEN not in link
    assert srv.start_link() != link                                    # each call is a new code
    assert login(srv, m.group(1))[0] == 200 and login(srv, m.group(1))[0] == 403


def test_the_code_token_and_cookie_secret_never_reach_the_log(srv, caplog):
    caplog.set_level(logging.DEBUG)
    code = srv.new_code()
    _, headers, body = login(srv, code)
    login(srv, "wrong-code-value")
    request(srv, "GET", "/api/state", headers={"X-Rex-Token": TOKEN})
    request(srv, "GET", "/api/state?t=" + TOKEN)
    text = caplog.text
    for secret in (code, TOKEN, srv.cookie_secret, "wrong-code-value"):
        assert secret not in text, secret


def test_the_old_token_paths_are_gone_from_the_code():
    for path in list(WEB.glob("*.py")) + list((WEB / "static").glob("*.js")) + [WEB / "static" / "index.html"]:
        text = path.read_text(encoding="utf-8")
        assert "rex-token" not in text and "__REX_TOKEN__" not in text and "?t=" not in text, path.name


def test_the_page_script_logs_in_with_the_fragment_code_then_the_cookie():
    js = (WEB / "static" / "app.js").read_text(encoding="utf-8")
    assert "#c=" in js or "location.hash" in js
    assert '"/api/login"' in js and "history.replaceState" in js and 'let TOKEN' in js
    assert "loginFailed" in js
