# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Opus review fixes for rex web S5 + S6: the cookie no longer yields the token, honest card state, a reload keeps
the session, a fresh start link from the console, IME-safe Esc, a dead rex closes the card. The page script has no
test runner (no Node, by decision): its rules are checked as text."""
import io
import json
import re
import sys
import threading
from pathlib import Path

import pytest

from ai_runtime_rex.web import __main__ as web_main
from ai_runtime_rex.web import server as server_mod
from ai_runtime_rex.web.config import Config
from tests.web.test_auth import TOKEN, login, request, srv  # noqa: F401  (srv is a fixture)

WEB = Path(__file__).resolve().parents[2] / "ai_runtime_rex" / "web"
APP = (WEB / "static" / "app.js").read_text(encoding="utf-8")
CARDS = (WEB / "static" / "cards.js").read_text(encoding="utf-8")
MANUAL = (Path(__file__).resolve().parent / "MANUAL.md").read_text(encoding="utf-8")
DESIGN = (Path(__file__).resolve().parents[2] / "docs" / "design" / "2026-12-12-rex-web.md").read_text(encoding="utf-8")
LANGS = ["en", "bg", "de", "fr", "ru", "zh"]


def func_body(js, name):
    m = re.search(r"(?:async )?function %s\(.*?\n}\n" % name, js, re.S)
    assert m, name
    return m.group(0)


# ---- 1. the cookie never yields the token ----
def test_the_cookie_alone_no_longer_returns_the_token(srv):
    _, headers, _ = login(srv, srv.new_code())
    pair = headers["Set-Cookie"].split(";")[0]
    assert login(srv, None, headers={"Cookie": pair})[0] == 403
    assert login(srv, {}, headers={"Cookie": pair})[0] == 403


def test_the_cookie_still_opens_events_and_images_only(srv):
    _, headers, _ = login(srv, srv.new_code())
    pair = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    assert request(srv, "GET", "/api/events?sid=nope", headers=pair)[0] == 404      # past the gate, no such session
    assert request(srv, "GET", "/api/image?sid=nope&path=a.png", headers=pair)[0] == 404
    assert request(srv, "GET", "/api/state", headers=pair)[0] == 403


def test_the_docs_no_longer_promise_a_cookie_login():
    for text in ((WEB / "server.py").read_text(encoding="utf-8"), (WEB / "routes.py").read_text(encoding="utf-8")):
        assert "the cookie alone returns the token" not in text


def test_the_page_keeps_the_token_in_session_storage():
    login_fn = func_body(APP, "login")
    assert "sessionStorage" in login_fn and "rexweb.token" in login_fn
    assert "sessionStorage.setItem" in login_fn and "sessionStorage.getItem" in login_fn


# ---- 2. the card shows "sending..." until the server says done ----
def test_the_card_is_final_only_on_permission_done():
    body = func_body(APP, "answerCard")
    assert "markDone" not in body and "markSending" in body and "markFailed" in body
    assert "409" in body                                   # "no such question": nothing to retry
    assert "markSending" in CARDS and "markFailed" in CARDS and "cardSending" in CARDS


def test_the_sending_state_blocks_a_second_click():
    assert "rexSending" in CARDS
    assert re.search(r"rexAnswer = .*?rexSending", CARDS, re.S)


def test_sending_string_exists_in_every_language_and_permmore_is_gone():
    for lang in LANGS:
        data = json.loads((WEB / "lang" / f"{lang}.json").read_text(encoding="utf-8"))
        assert data.get("cardSending"), lang
        assert "permMore" not in data, lang


# ---- 3. a reload keeps the session ----
def test_the_session_id_survives_a_reload_and_pagehide_does_not_close_it():
    assert "sessionStorage" in APP and "rexweb.sid" in APP
    assert "pagehide" not in APP and "/api/close" not in APP and '"close"' not in APP


def test_a_lost_session_is_forgotten_not_looped():
    assert "removeItem" in APP and "rexweb.sid" in func_body(APP, "openStream")


def test_manual_and_design_match_the_reload_behaviour():
    step7 = MANUAL.split("\n7.", 1)[1].split("\n8.", 1)[0]
    assert "cookie login" not in step7 and "start link" in step7
    assert "sessionStorage" in DESIGN.split("| R10 |", 1)[1].split("\n", 1)[0]
    assert "120 s" in DESIGN.split("| R10 |", 1)[1].split("\n", 1)[0]


# ---- 4. a fresh start link from the running server ----
def test_enter_in_the_console_prints_a_fresh_working_link(srv):
    out = io.StringIO()
    web_main.watch_console(srv, io.StringIO("\n\nx\n"), out)
    links = re.findall(r"Open: (http\S+)", out.getvalue())
    assert len(links) == 3 and len(set(links)) == 3
    code = links[0].split("#c=")[1]
    assert login(srv, code)[0] == 200 and login(srv, code)[0] == 403


def test_the_console_watcher_ends_at_end_of_input(srv):
    out = io.StringIO()
    t = threading.Thread(target=web_main.watch_console, args=(srv, io.StringIO(""), out))
    t.start()
    t.join(5)
    assert not t.is_alive() and out.getvalue() == ""


def test_the_help_and_manual_mention_the_enter_key():
    assert "Enter" in web_main.parse_args.__globals__["EPILOG"]
    assert "Enter" in MANUAL


# ---- 5. Esc inside an IME composition is ignored ----
def test_escape_is_ignored_while_composing():
    keys = func_body(APP, "keys")
    assert "isComposing" in keys and "229" in keys


# ---- 6. a send that fails still closes the card everywhere ----
class DeadRex:
    running = True

    def send(self, obj):
        return False


def test_a_failed_send_pushes_permission_done_ended():
    ses = server_mod.Session("s")
    ses.rex = DeadRex()
    ses.push({"type": "permission", "id": "p1", "tool": "bash"})
    assert ses.reply("p1", "allow_once") == "not running"
    done = [e for _, e in ses.since(0, 0) if e["type"] == "permission_done"]
    assert done == [{"type": "permission_done", "id": "p1", "decision": "ended"}]


# ---- 8. docs ----
def test_manual_step_1_names_the_button_as_the_page_does():
    en = json.loads((WEB / "lang" / "en.json").read_text(encoding="utf-8"))
    assert "Always allow in" in en["allowFolder"] and "Always allow in" in MANUAL
    assert "Always for `<folder>`" not in MANUAL


# ---- 9. no container engine: one clear line ----
def test_a_missing_engine_gives_one_clear_tool_error(monkeypatch):
    monkeypatch.setattr(server_mod.shutil, "which", lambda name: None)
    ses = server_mod.Session("s")
    ses.push({"type": "tool_end", "ok": False, "name": "bash",
              "error": "Tool execution failed: container engine call failed: [WinError 2] The system cannot find the file"})
    ev = [e for _, e in ses.since(0, 0)][0]
    assert ev["error"] == server_mod.NO_ENGINE and "--local-tools" in ev["error"] and "docker/podman" in ev["error"]


def test_other_tool_errors_and_present_engines_are_untouched(monkeypatch):
    ses = server_mod.Session("s")
    monkeypatch.setattr(server_mod.shutil, "which", lambda name: None)
    ses.push({"type": "tool_end", "ok": False, "error": "boom"})
    monkeypatch.setattr(server_mod.shutil, "which", lambda name: "/usr/bin/" + name)
    ses.push({"type": "tool_end", "ok": False, "error": "container engine call failed: exit 1"})
    assert [e["error"] for _, e in ses.since(0, 0)] == ["boom", "container engine call failed: exit 1"]


def test_the_start_warns_once_when_no_engine_and_no_local_tools(monkeypatch):
    monkeypatch.setattr(server_mod.shutil, "which", lambda name: None)
    assert "--local-tools" in server_mod.engine_warning(Config(local_tools=False))
    assert server_mod.engine_warning(Config(local_tools=True)) is None
    monkeypatch.setattr(server_mod.shutil, "which", lambda name: "/x/" + name)
    assert server_mod.engine_warning(Config(local_tools=False)) is None


# ---- 10. tool rows keep the event order; short args ----
def test_a_tool_row_closes_the_text_bubble_so_later_text_goes_below_it():
    on_event = func_body(APP, "onEvent")
    start = on_event.split('case "tool_start":')[1].split("break;")[0]
    assert "endSegment" in start and "endSegment" in APP
    seg = func_body(APP, "endSegment")
    assert "current = null" in seg and "streaming" in seg and "split = true" in seg


def test_final_does_not_repeat_text_already_shown_in_earlier_bubbles():
    assert "finishAnswer" in func_body(APP, "onEvent").split('case "final"')[1].split('case "error"')[0]
    assert "split" in func_body(APP, "finishAnswer")


def test_a_tool_row_shows_a_short_form_and_keeps_the_full_arguments():
    assert re.search(r"a\.operation", CARDS) and "JSON.stringify(ev.args || {}, null, 2)" in CARDS


def test_manual_has_the_tool_row_order_step():
    assert "before the text that follows" in MANUAL and "fileops read notes.txt" in MANUAL


# ---- 11. Enter sends, Shift+Enter is a new line ----
def test_enter_sends_and_shift_enter_is_a_new_line():
    fn = func_body(APP, "inputKey")
    assert 'e.key !== "Enter"' in fn or 'e.key === "Enter"' in fn
    assert "isComposing" in fn and "229" in fn and "shiftKey" in fn and "send()" in fn
    assert "inputKey" in APP.split("function inputKey")[1] and 'addEventListener("keydown", inputKey)' in APP


def test_an_empty_prompt_is_not_sent_and_enter_never_answers_a_card():
    assert "!text.trim()" in func_body(APP, "send")
    assert "denyOldest" not in func_body(APP, "inputKey") and "rexAnswer" not in func_body(APP, "inputKey")


def test_the_hint_and_the_manual_say_enter_sends():
    for lang in LANGS:
        data = json.loads((WEB / "lang" / f"{lang}.json").read_text(encoding="utf-8"))
        hint = data["placeholder"]
        assert "Shift" in hint and "Ctrl+Enter" not in hint, lang
    assert "Shift+Enter" in MANUAL


# ---- 12. one round button inside the prompt box: Send, or Stop while busy ----
HTML = (WEB / "static" / "index.html").read_text(encoding="utf-8")
CSS = (WEB / "static" / "style.css").read_text(encoding="utf-8")


def test_the_prompt_box_holds_one_round_button_and_no_separate_stop():
    assert re.search(r'class="composer".*<textarea id="input".*<button id="send"', HTML, re.S)
    assert 'id="stop"' not in HTML and "<svg" in HTML
    assert ".composer" in CSS and "border-radius: 50%" in CSS and "position: absolute" in CSS


def test_the_button_turns_into_stop_while_busy():
    status = func_body(APP, "setStatus")
    assert "busy" in status and "aria-label" in status and 't("stop")' in status and 't("send")' in status
    assert re.search(r'\$\("send"\)\.addEventListener\("click", \(\) => \(busy \? stop\(\) : send\(\)\)\)', APP)
    assert '$("stop")' not in APP


def test_escape_stops_a_busy_run_only_when_no_card_is_open():
    keys = func_body(APP, "keys")
    assert keys.index("denyOldest") < keys.index("stop()") and "pendingCount()" in keys.split("stop()")[0]


def test_aria_labels_exist_in_every_language_and_manual_has_the_step():
    for lang in LANGS:
        data = json.loads((WEB / "lang" / f"{lang}.json").read_text(encoding="utf-8"))
        assert data["send"] and data["stop"] and "Alt-S" in data["keys"] and "Alt-T" in data["keys"], lang
    assert "round button" in MANUAL
