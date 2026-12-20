# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Opus recheck of the S5/S6 fixes: a state event on every stream connect, a chat event for each turn, short page
functions, a 404 closes a card, the engine check outside the lock."""
import http.client
import json
import re
from pathlib import Path

from ai_runtime_rex.web import server as server_mod
from tests.web.test_auth import TOKEN, login, request, srv  # noqa: F401  (srv is a fixture)
from tests.web.test_review_s56 import APP, MANUAL, func_body

WEB = Path(__file__).resolve().parents[2] / "ai_runtime_rex" / "web"
MAX_FUNCTION_LINES = 60


class Rex:
    running = True

    def __init__(self):
        self.sent = []

    def send(self, obj):
        self.sent.append(obj)
        return True

    def stop(self):
        self.running = False


# ---- MED-1: a state event first on every stream connect ----
def test_the_state_event_tells_the_truth_about_the_session():
    ses = server_mod.Session("s")
    assert ses.state_event()["running"] is False
    ses.rex = Rex()
    ses.workspace, ses.model, ses.endpoint, ses.busy = "W", "m", "http://e", True
    assert ses.state_event() == {"type": "web", "kind": "state", "running": True, "ready": False, "busy": True, "model": "m",
                                 "workspace": "W", "endpoint": "http://e"}


def test_the_event_stream_starts_with_the_state_even_when_old_events_were_dropped(srv):
    ses = srv.new_session()
    ses.rex = Rex()
    ses.workspace = "W"
    for i in range(server_mod.MAX_EVENTS + 50):            # ready / starting are long gone from the buffer
        ses.push({"type": "token", "text": "x"})
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    c.request("GET", "/api/events?sid=" + ses.sid, headers={"Host": "127.0.0.1:%d" % srv.port, "X-Rex-Token": TOKEN})
    r = c.getresponse()
    first = b""
    while b"\n\n" not in first:
        first += r.fp.readline()
    c.close()
    ev = json.loads(first.split(b"data: ", 1)[1])
    assert ev["kind"] == "state" and ev["running"] is True and ev["workspace"] == "W"
    assert not first.startswith(b"id:")                     # the state is not part of the replay numbering


def test_the_page_restores_its_state_from_the_state_event():
    web = func_body(APP, "onWeb")
    assert '"state"' in web and "running = " in web and "busy = " in web and "startedWith" in web
    init = func_body(APP, "init")
    assert "startedWith = {" not in init                   # LOW-4: not from the input fields


# ---- MED-2: a chat event for each turn ----
def test_a_chat_pushes_a_web_chat_event_and_the_page_draws_the_user_block_from_it():
    ses = server_mod.Session("s")
    ses.rex = Rex()
    assert ses.chat("hello") is None
    assert [e for _, e in ses.since(0, 0)] == [{"type": "web", "kind": "chat", "text": "hello"}]
    assert ses.chat("again") == "busy" and len(ses.events) == 1       # a busy refusal leaves no event
    web = func_body(APP, "onWeb")
    assert '"chat"' in web and "block user" in web and "busy = true" in web
    assert "block user" not in func_body(APP, "sendText")


def test_a_failed_send_ends_the_turn_with_an_error_event():
    class Dead(Rex):
        def send(self, obj):
            return False
    ses = server_mod.Session("s")
    ses.rex = Dead()
    assert ses.chat("hi") == "not running" and not ses.busy
    assert [e["type"] for _, e in ses.since(0, 0)] == ["web", "error"]


# ---- MED-3: function length of the page scripts ----
def js_functions(text):
    lines = text.split("\n")
    out = []
    for i, line in enumerate(lines):
        m = re.match(r"(?:export )?(?:async )?function (\w+)\(", line)
        if m:
            j = i
            while j < len(lines) and not re.match(r"^\}", lines[j]):
                j += 1
            out.append((m.group(1), j - i + 1))
    return out


def test_no_page_function_is_longer_than_60_lines():
    seen = 0
    for path in sorted((WEB / "static").glob("*.js")):
        for name, n in js_functions(path.read_text(encoding="utf-8").replace("\r\n", "\n")):
            seen += 1
            assert n <= MAX_FUNCTION_LINES, "%s: %s is %d lines" % (path.name, name, n)
    assert seen > 30


# ---- LOW-5 / LOW-6 / LOW-7 ----
def test_a_404_closes_the_card_as_ended():
    body = func_body(APP, "answerCard")
    assert "404" in body and "409" in body


def test_the_engine_check_runs_before_the_lock(monkeypatch):
    seen = []
    ses = server_mod.Session("s")

    class Spy:
        def __enter__(self):
            seen.append("lock")

        def __exit__(self, *a):
            return False
        notify_all = staticmethod(lambda: None)

    monkeypatch.setattr(server_mod.shutil, "which", lambda n: seen.append("which") or None)
    ses.cond = Spy()
    ses.push({"type": "tool_end", "ok": False, "error": "container engine call failed: x"})
    assert seen.index("which") < seen.index("lock")


def test_the_manual_numbers_run_in_order_and_mention_the_duplicated_tab():
    nums = [int(m.group(1)) for m in re.finditer(r"^(\d+)[a-z]?\. ", MANUAL, re.M)]
    assert nums == sorted(nums) and len(nums) == len(set(nums))
    assert "duplicated tab" in MANUAL


# ---- round 3: N1 ready flag, N2 fields from the state, N3 one error line ----
def test_the_state_event_carries_a_ready_flag_set_by_the_ready_event():
    ses = server_mod.Session("s")
    ses.rex = Rex()
    assert ses.state_event()["ready"] is False                 # process alive, "ready" not seen yet
    ses.push({"type": "ready", "model": "m"})
    assert ses.state_event()["ready"] is True
    ses.push({"type": "exit", "code": 0})
    assert ses.state_event()["ready"] is False


def test_the_page_keeps_the_start_guard_until_ready():
    web = func_body(APP, "onWeb")
    state = web.split('"state"')[1]
    assert "ev.ready" in state and "starting = " in state
    assert "starting = true" not in state
    assert 'starting = false' not in web.split('"starting"')[1].split('"failed"')[0]   # the replayed event leaves it


def test_a_reload_fills_the_fields_from_the_state_so_restart_is_not_hot():
    state = func_body(APP, "onWeb").split('"state"')[1]
    assert '$("workspace").value = ' in state and '$("endpoint").value = ' in state
    assert '? (ev.endpoint || "") : ""' not in state


def test_a_failed_chat_keeps_one_error_line_and_does_not_restore_the_text():
    send = func_body(APP, "sendText")
    assert '"not running"' in send                              # the server already pushed an error event for it
    assert send.index('"not running"') < send.index('$("input").value = text')
