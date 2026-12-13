# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""S6: inline tool rows and permission cards. The server side is tested for real; the page script has no test
runner (no Node, by decision), so its rules are checked as text here and as a manual list in ``MANUAL.md``."""
import json
import re
from pathlib import Path

import pytest

from ai_runtime_rex.web import server as server_mod

WEB = Path(__file__).resolve().parents[2] / "ai_runtime_rex" / "web"
JS = (WEB / "static" / "cards.js")
APP = (WEB / "static" / "app.js")
HTML = (WEB / "static" / "index.html")
LANGS = ["en", "bg", "de", "fr", "ru", "zh"]
NEW_KEYS = ["allowFolder", "remembers", "waiting", "answeredAllowOnce", "answeredAllowAlways", "answeredAllowFolder",
            "answeredDeny", "answeredElsewhere", "cardEnded", "toolRunning", "toolDenied", "expand"]


class FakeRex:
    running = True

    def __init__(self):
        self.sent = []

    def send(self, obj):
        self.sent.append(obj)
        return True


def session():
    ses = server_mod.Session("s")
    ses.rex = FakeRex()
    return ses


# ---------- server ----------
def test_the_second_answer_is_refused_and_rex_hears_only_the_first():
    ses = session()
    ses.push({"type": "permission", "id": "p1", "tool": "bash"})
    assert ses.reply("p1", "allow_once") is None
    assert ses.reply("p1", "deny") == "no such question"
    assert ses.rex.sent == [{"type": "permission_reply", "id": "p1", "decision": "allow_once"}]


def test_permission_done_reaches_every_window():
    ses = session()
    ses.push({"type": "permission", "id": "p1", "tool": "bash"})
    window_a = ses.since(0, 0)
    window_b = ses.since(0, 0)
    assert [e["id"] for _, e in window_a if e["type"] == "permission"] == ["p1"]
    ses.reply("p1", "allow_always")
    for seen in (window_a, window_b):                      # both windows poll again from where they were
        last = seen[-1][0]
        done = [e for _, e in ses.since(last, 0) if e["type"] == "permission_done"]
        assert done == [{"type": "permission_done", "id": "p1", "decision": "allow_always"}]


def test_a_folder_answer_passes_through():
    ses = session()
    ses.push({"type": "permission", "id": "p1", "tool": "edit", "remember_folder": "src"})
    assert ses.reply("p1", "allow_always_folder") is None
    assert ses.rex.sent[-1]["decision"] == "allow_always_folder"
    ses.push({"type": "permission", "id": "p2", "tool": "edit"})
    assert ses.reply("p2", "who-knows") is None and ses.rex.sent[-1]["decision"] == "deny"     # unknown = deny


def test_a_session_that_ends_closes_its_open_questions_in_every_window():
    ses = session()
    ses.push({"type": "permission", "id": "p1", "tool": "bash"})
    ses.push({"type": "permission", "id": "p2", "tool": "bash"})
    ses.push({"type": "exit", "code": 0})
    done = [e for _, e in ses.since(0, 0) if e["type"] == "permission_done"]
    assert sorted(e["id"] for e in done) == ["p1", "p2"] and {e["decision"] for e in done} == {"ended"}
    assert ses.reply("p1", "allow_once") == "no such question"


def test_a_restart_closes_open_questions_too():
    ses = session()
    ses.push({"type": "permission", "id": "p1", "tool": "bash"})
    ses.close_questions("ended")
    assert [e["id"] for _, e in ses.since(0, 0) if e["type"] == "permission_done"] == ["p1"]


# ---------- the page (text checks) ----------
def test_the_card_script_is_served():
    assert "cards.js" in server_mod.STATIC and JS.is_file()


def test_the_card_script_follows_the_card_rules():
    js = JS.read_text(encoding="utf-8")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "document.write" not in js
    assert "textContent" in js
    assert "GRACE_MS = 400" in js                                   # keys / clicks are ignored for 400 ms
    assert "allow_always_folder" in js and "remember_folder" in js and "ev.remember" in js
    assert ".focus(" not in js and "autofocus" not in js              # no default button
    assert "Escape" in js or "Esc" in js
    for flag in ("has_secret", "has_hidden", "truncated", "deny_only", "nonascii_command", "long_command", "inner_shell",
                 "encoded_command", "decoded_exec", "downloads_code"):
        assert flag in js, flag
    assert "disabled" in js                                          # Allow is not offered on a deny-only card


def test_deny_only_cards_offer_no_allow_button():
    js = JS.read_text(encoding="utf-8")
    assert re.search(r"deny_only\s*\|\|\s*ev\.truncated|ev\.truncated\s*\|\|\s*ev\.deny_only", js)


def test_the_modal_is_gone_and_the_waiting_button_exists():
    html = HTML.read_text(encoding="utf-8")
    assert "<dialog" not in html and 'id="waiting"' in html
    app = APP.read_text(encoding="utf-8")
    assert "showModal" not in app and "./cards.js" in app
    assert "permission_done" in app and "buildToolRow" in app and "finishToolRow" in app


def test_new_strings_exist_in_every_language():
    for lang in LANGS:
        data = json.loads((WEB / "lang" / f"{lang}.json").read_text(encoding="utf-8"))
        for key in NEW_KEYS:
            assert data.get(key), (lang, key)


def test_the_tool_rows_are_inline_collapsible_and_textcontent_only():
    js = JS.read_text(encoding="utf-8")
    assert "details" in js and "summary" in js
    assert "buildToolRow" in js and "finishToolRow" in js and "ev.ms" in js and "ev.preview" in js and "ev.diff" in js


def test_the_manual_checklist_exists():
    text = (Path(__file__).resolve().parent / "MANUAL.md").read_text(encoding="utf-8")
    for needle in ("no button is pre-selected", "400 ms", "Esc", "folder button", "hidden characters", "waiting",
                   "second window", "Deny"):
        assert needle in text, needle
