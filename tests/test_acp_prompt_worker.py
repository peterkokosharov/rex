# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Characterisation of ``ACPServer._prompt_worker`` (cleanup plan step 11, written before it was split): every
event kind of the rex child, in a synchronous call with a fake session; the exact ACP messages written."""

from __future__ import annotations

import io
import json
import queue

from ai_runtime_rex.core.acp import ACPServer


class _Session:
    def __init__(self, events, accept=True, cancel=False):
        self.events = queue.Queue()
        for e in events:
            self.events.put(e)
        self.accept, self.cancel_requested, self.busy = accept, cancel, True
        self.sent = []

    def send(self, item):
        self.sent.append(item)
        return self.accept


def _run(events, accept=True, cancel=False):
    out = io.StringIO()
    server = ACPServer({}, stream_out=out)
    logs = []
    server.log = logs.append
    session = _Session(events, accept, cancel)
    run = {"id": 7, "sid": "s1", "text": "hi", "message_id": "msg_t", "token": "t", "tokens": "", "streamed": False,
           "tools": 0}
    server._prompt_worker(session, run)
    updates = [json.loads(line)["params"]["update"] for line in out.getvalue().splitlines()]
    return {"updates": updates, "done": server.queue.get_nowait(), "sent": session.sent, "logs": logs,
            "busy": session.busy, "run": run}


def _chunk(text):
    return {"sessionUpdate": "agent_message_chunk", "messageId": "msg_t", "content": {"type": "text", "text": text}}


def test_tokens_tools_and_final():
    r = _run([
        {"type": "ready"}, {"type": "tool_end", "ok": True},  # a tool_end before any tool_start is ignored
        {"type": "token", "text": "A"}, {"type": "token", "text": ""}, {"type": "token", "text": 5},
        {"type": "tool_start", "name": "bash", "args": {"command": "ls"}},
        {"type": "tool_end", "ok": True},
        {"type": "tool_start", "args": "not a dict"},
        {"type": "tool_end", "ok": False, "error": "boom"},
        {"type": "tool_start", "name": "fileops", "args": {"operation": "read", "path": "x"}},
        {"type": "tool_end", "ok": False},
        {"type": "reset_ok"}, {"type": "model_ok"}, {"type": "bye"}, {"type": "mystery"},
        {"type": "final", "text": "ignored, already streamed"},
        {"type": "token", "text": "never read"},
    ])
    assert r["sent"] == [{"type": "chat", "text": "hi"}]
    assert r["done"] == ("done", 7, "end_turn") and r["busy"] is False and r["logs"] == []
    assert r["run"]["tokens"] == "A" and r["run"]["tools"] == 3
    u = r["updates"]
    assert u[0] == _chunk("A")
    assert u[1]["sessionUpdate"] == "tool_call" and u[1]["toolCallId"] == "call_t_1" and u[1]["name"] == "bash"
    assert u[1]["status"] == "pending" and u[1]["rawInput"] == {"command": "ls"}
    assert set(u[1]) == {"sessionUpdate", "toolCallId", "title", "name", "kind", "status", "rawInput"}
    assert u[2] == {"sessionUpdate": "tool_call_update", "toolCallId": "call_t_1", "status": "in_progress"}
    assert u[3] == {"sessionUpdate": "tool_call_update", "toolCallId": "call_t_1", "status": "completed"}
    assert u[4]["name"] == "tool" and u[4]["rawInput"] == {} and u[4]["toolCallId"] == "call_t_2"
    assert u[6] == {"sessionUpdate": "tool_call_update", "toolCallId": "call_t_2", "status": "failed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "boom"}}]}
    assert u[9] == {"sessionUpdate": "tool_call_update", "toolCallId": "call_t_3", "status": "failed"}
    assert len(u) == 10


def test_final_text_is_sent_when_nothing_was_streamed():
    r = _run([{"type": "final", "text": "whole answer"}])
    assert r["updates"] == [_chunk("whole answer")] and r["done"] == ("done", 7, "end_turn")
    assert _run([{"type": "final", "text": ""}])["updates"] == []


def test_error_eof_and_cancel():
    r = _run([{"type": "error", "message": "bad model"}])
    assert r["updates"] == [_chunk("[rex error] bad model")]
    assert _run([{"type": "error"}])["updates"] == [_chunk("[rex error] rex error")]
    r = _run([{"type": "_eof"}])
    assert r["updates"] == [_chunk("[rex process exited]")] and r["done"] == ("done", 7, "end_turn")
    r = _run([{"type": "token", "text": "x"}, {"type": "_eof"}], cancel=True)
    assert r["updates"] == [_chunk("x")] and r["done"] == ("done", 7, "cancelled")
    r = _run([{"type": "final", "text": "y"}], cancel=True)
    assert r["done"] == ("done", 7, "cancelled")


def test_permission_is_denied():
    r = _run([{"type": "permission", "id": "p1", "tool": "bash", "summary": "bash: make"}, {"type": "final"}])
    assert r["sent"][1] == {"type": "permission_reply", "id": "p1", "decision": "deny"}
    assert r["logs"] == ["s1: permission denied (not supported over ACP yet): bash: bash: make"]


def test_child_not_accepting_and_failures():
    r = _run([], accept=False)
    assert r["updates"] == [_chunk("[rex error] rex process is not accepting commands")]
    assert r["logs"] == ["prompt t failed: rex process is not accepting commands"]
    assert r["done"] == ("done", 7, "end_turn") and r["busy"] is False
    r = _run([{"type": "token", "text": "a"}, "not a dict"])
    assert r["updates"][-1]["content"]["text"].startswith("[rex error] ") and r["done"][2] == "end_turn"
