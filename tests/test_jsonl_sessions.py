# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Sessions over the JSONL bridge (design 2026-12-12-rex-web, G2).

``--jsonl`` honours ``--session ID`` / ``--continue``: ``ready.session``, a ``history`` event on resume, a save
after every chat, ``reset`` starts a new session (``reset_ok.session``) and the ``sessions`` command lists this
workspace's sessions. A bad id is an ``error`` event, never a crash.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from ai_runtime_rex.core.cli.jsonl_bridge import run_jsonl
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm import ChatMessage, ToolCall
from ai_runtime_rex.core.session import SessionStore


class StateLoop:
    """Fake agent loop with a real message list, like AgentLoop.state.messages."""

    def __init__(self, bridge, reply: str = "answer", tools: bool = False) -> None:
        self.bridge = bridge
        self.reply = reply
        self.tools = tools
        self.state = SimpleNamespace(messages=[])
        self.llm = SimpleNamespace(default_model="m")

    def run(self, prompt: str) -> str:
        self.state.messages.append(ChatMessage(role="user", content=prompt))
        if self.tools:
            call = ToolCall(id="c1", type="function", function={"name": "fileops", "arguments": "{}"})
            self.state.messages.append(ChatMessage(role="assistant", content="", tool_calls=[call]))
            self.state.messages.append(ChatMessage(role="tool", content="file text", tool_call_id="c1"))
        self.state.messages.append(ChatMessage(role="assistant", content=self.reply))
        self.bridge.on_token(self.reply)
        return self.reply

    def reset_context(self) -> None:
        self.state.messages = []


@pytest.fixture
def ws(tmp_path, monkeypatch):
    w = tmp_path / "ws"
    w.mkdir()
    monkeypatch.chdir(w)
    return w


def _config(tmp_path) -> Config:
    return Config({"liteLLM": {"base_url": "http://dummy:4000", "api_key": "dummy", "model": "m1"},
                   "session": {"dir": str(tmp_path / "sessions")}})


def _run(tmp_path, lines, session=None, continue_last=False, tools=False):
    out = io.StringIO()
    holder = {}

    def factory(bridge):
        holder["loop"] = StateLoop(bridge, tools=tools)
        return holder["loop"]

    text = "".join(json.dumps(x) + "\n" for x in lines)
    rc = run_jsonl(_config(tmp_path), loop_factory=factory, stream=io.StringIO(text), out=out,
                   session=session, continue_last=continue_last)
    assert rc == 0
    return [json.loads(line) for line in out.getvalue().splitlines()], holder["loop"]


CHAT = {"type": "chat", "text": "hi there"}
BYE = {"type": "bye"}


def _files(tmp_path):
    d = tmp_path / "sessions"
    return sorted(p.name for p in d.glob("*.jsonl")) if d.is_dir() else []


def test_without_flags_no_session_and_nothing_written(tmp_path, ws):
    events, _ = _run(tmp_path, [CHAT, BYE])
    assert "session" not in events[0]
    assert not any(e["type"] == "history" for e in events)
    assert _files(tmp_path) == []


def test_continue_with_nothing_starts_a_new_session_and_saves_after_final(tmp_path, ws):
    events, _ = _run(tmp_path, [CHAT, BYE], continue_last=True)
    sid = events[0]["session"]
    assert events[0]["type"] == "ready" and sid
    assert not any(e["type"] == "history" for e in events)
    stored = SessionStore.open(tmp_path / "sessions", sid).load_messages()
    assert [(m.role, m.content) for m in stored] == [("user", "hi there"), ("assistant", "answer")]


def test_resume_loads_messages_sends_history_and_appends_only_new(tmp_path, ws):
    first, _ = _run(tmp_path, [CHAT, BYE], continue_last=True)
    sid = first[0]["session"]
    events, loop = _run(tmp_path, [{"type": "chat", "text": "again"}, BYE], session=sid)
    assert events[0] == {"type": "ready", "model": "m1", "session": sid}
    assert events[1] == {"type": "history", "session": sid, "messages": [
        {"role": "user", "text": "hi there"}, {"role": "assistant", "text": "answer"}]}
    stored = SessionStore.open(tmp_path / "sessions", sid).load_messages()
    assert [m.content for m in stored] == ["hi there", "answer", "again", "answer"]
    assert len(loop.state.messages) == 4


def test_continue_picks_this_workspace_latest(tmp_path, ws):
    first, _ = _run(tmp_path, [CHAT, BYE], continue_last=True)
    events, _ = _run(tmp_path, [BYE], continue_last=True)
    assert events[0]["session"] == first[0]["session"]
    assert events[1]["type"] == "history"


def test_history_summarises_tool_calls_in_one_line(tmp_path, ws):
    first, _ = _run(tmp_path, [CHAT, BYE], continue_last=True, tools=True)
    events, _ = _run(tmp_path, [BYE], session=first[0]["session"])
    assert events[1]["messages"] == [
        {"role": "user", "text": "hi there"},
        {"role": "tool", "text": "fileops"},
        {"role": "assistant", "text": "answer"},
    ]


def test_reset_starts_a_new_session(tmp_path, ws):
    events, _ = _run(tmp_path, [CHAT, {"type": "reset"}, {"type": "chat", "text": "second"}, BYE],
                     continue_last=True)
    old = events[0]["session"]
    reset = next(e for e in events if e["type"] == "reset_ok")
    assert reset["session"] and reset["session"] != old
    assert [m.content for m in SessionStore.open(tmp_path / "sessions", old).load_messages()] == ["hi there", "answer"]
    assert [m.content for m in SessionStore.open(tmp_path / "sessions", reset["session"]).load_messages()] == [
        "second", "answer"]


def test_reset_without_a_store_has_no_session(tmp_path, ws):
    events, _ = _run(tmp_path, [{"type": "command", "name": "reset"}, BYE])
    assert {"type": "reset_ok"} in events


def test_sessions_lists_only_this_workspace(tmp_path, ws):
    other = tmp_path / "other"
    other.mkdir()
    foreign = SessionStore(tmp_path / "sessions", cwd=str(other), model="x")
    foreign.append_message(ChatMessage(role="user", content="elsewhere"))
    first, _ = _run(tmp_path, [CHAT, BYE], continue_last=True)
    events, _ = _run(tmp_path, [{"type": "command", "name": "sessions"}, BYE])
    listing = next(e for e in events if e["type"] == "sessions")
    assert [i["id"] for i in listing["items"]] == [first[0]["session"]]
    item = listing["items"][0]
    assert set(item) == {"id", "when", "title", "model", "turns", "size"}
    assert item["title"] == "hi there" and item["model"] == "m1" and item["turns"] == 1 and item["size"] > 0


def test_sessions_skips_empty_ones_but_keeps_the_current(tmp_path, ws):
    events, _ = _run(tmp_path, [{"type": "reset"}, {"type": "command", "name": "sessions"}, BYE],
                     continue_last=True)
    current = next(e for e in events if e["type"] == "reset_ok")["session"]
    listing = next(e for e in events if e["type"] == "sessions")
    assert [i["id"] for i in listing["items"]] == [current]  # the first, empty session is not listed


@pytest.mark.parametrize("bad", ["../x", "a b", "x" * 81, "a.b"])
def test_bad_session_id_is_an_error_not_a_crash(tmp_path, ws, bad):
    events, _ = _run(tmp_path, [CHAT, BYE], session=bad)
    assert events[0]["type"] == "ready" and "session" not in events[0]
    assert events[1]["type"] == "error" and "invalid session id" in events[1]["message"]
    assert {"type": "final", "text": "answer"} in events
    assert _files(tmp_path) == []


def test_runtime_passes_session_flags_to_the_bridge(monkeypatch):
    import ai_runtime_rex.core.cli as cli
    from runtime.__main__ import _dispatch, create_parser

    seen = {}
    monkeypatch.setattr(cli, "run_jsonl", lambda config, **kw: seen.update(kw) or 0)
    assert _dispatch(create_parser().parse_args(["--jsonl", "--session", "abc"]), Config({}), None) == 0
    assert seen == {"session": "abc", "continue_last": False}
    assert _dispatch(create_parser().parse_args(["--jsonl", "--continue"]), Config({}), None) == 0
    assert seen == {"session": None, "continue_last": True}
    seen.clear()
    assert _dispatch(create_parser().parse_args(["--jsonl"]), Config({}), None) == 0
    assert seen == {}  # plain --jsonl: the call is unchanged


def test_oneshot_uses_the_moved_session_helpers():
    import ai_runtime_rex.core.session as session
    import runtime.oneshot as oneshot

    assert oneshot.open_session is session.open_session
    assert oneshot.save_session is session.save_session


# ---------- S2b (review of S0-S2) ----------

def test_a_failed_chat_is_still_saved(tmp_path, ws):
    out = io.StringIO()

    def factory(bridge):
        loop = StateLoop(bridge)

        def run(prompt):
            loop.state.messages.append(ChatMessage(role="user", content=prompt))
            raise RuntimeError("boom")
        loop.run = run
        return loop

    run_jsonl(_config(tmp_path), loop_factory=factory, stream=io.StringIO(json.dumps(CHAT) + "\n"), out=out,
              continue_last=True)
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    assert {"type": "error", "message": "boom"} in events
    stored = SessionStore.open(tmp_path / "sessions", events[0]["session"]).load_messages()
    assert [m.content for m in stored] == ["hi there"]


def test_a_save_error_is_an_error_event_not_a_crash(tmp_path, ws, monkeypatch):
    import ai_runtime_rex.core.cli.jsonl_sessions as js

    def broken(*a, **k):
        raise TypeError("odd payload")
    monkeypatch.setattr(js, "save_session", broken)
    events, _ = _run(tmp_path, [CHAT, CHAT, BYE], continue_last=True)
    assert [e["type"] for e in events].count("final") == 2
    assert {"type": "error", "message": "session not saved: odd payload"} in events
    assert events[-1] == {"type": "bye"}


def test_resume_of_another_folders_session_is_refused(tmp_path, ws):
    other = tmp_path / "other"
    other.mkdir()
    foreign = SessionStore(tmp_path / "sessions", cwd=str(other), model="x")
    foreign.append_message(ChatMessage(role="user", content="elsewhere"))
    events, loop = _run(tmp_path, [BYE], session=foreign.id)
    assert "session" not in events[0]
    assert events[1]["type"] == "error" and "another folder" in events[1]["message"]
    assert loop.state.messages == []


def test_listing_id_is_the_file_name(tmp_path, ws):
    first, _ = _run(tmp_path, [CHAT, BYE], continue_last=True)
    sid = first[0]["session"]
    (tmp_path / "sessions" / f"{sid}.jsonl").rename(tmp_path / "sessions" / "copied.jsonl")
    events, _ = _run(tmp_path, [{"type": "command", "name": "sessions"}, BYE])
    assert [i["id"] for i in next(e for e in events if e["type"] == "sessions")["items"]] == ["copied"]


def test_session_files_and_history_are_masked_and_history_is_capped(tmp_path, ws, monkeypatch):
    import ai_runtime_rex.core.cli.jsonl_sessions as js
    monkeypatch.setattr(js, "HISTORY_ITEMS", 3)
    secret = "my key: AI_REX_API_KEY=sk-live-999"
    first, _ = _run(tmp_path, [{"type": "chat", "text": secret}, CHAT, BYE], continue_last=True)
    sid = first[0]["session"]
    raw = (tmp_path / "sessions" / f"{sid}.jsonl").read_text(encoding="utf-8")
    assert "sk-live-999" not in raw and "AI_REX_API_KEY=***" in raw
    events, _ = _run(tmp_path, [BYE], session=sid)
    history = events[1]["messages"]
    assert history[0] == {"role": "notice", "text": "... (1 earlier messages not shown)"}
    assert len(history) == 4 and "sk-live-999" not in json.dumps(history)
