# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The scenarios behind the transcripts in ``transcripts/`` (used only by ``record.py``; replay needs the files).

Each scenario: ``name -> (header, steps)``. ``header`` = engine arguments (after ``python -P``) and the mock
model's script; ``steps`` = ``("send", msg)``, ``("until", pattern)`` (read engine output up to and including the
first message that contains ``pattern``), ``("raw", line)`` (send a line as it is, not JSON-encoded) and ``("eof",)`` (read until the engine exits).
"""
from __future__ import annotations

JSONL = ["-m", "runtime", "--jsonl", "--local-tools"]
ACP = ["-m", "runtime", "--acp", "--local-tools"]
ECHO = {"tool": "bash", "args": {"command": "env echo hi"}}  # env: a wrapper, never on the allowed list -> the question is asked
SID = "sess_<1>"


def _chat(text: str) -> list[tuple]:
    return [("send", {"type": "chat", "text": text}), ("until", {"type": "context"})]


def _ask(decision: str) -> list[tuple]:
    return [("send", {"type": "chat", "text": "run echo"}), ("until", {"type": "permission"}),
            ("send", {"type": "permission_reply", "id": "perm-1", "decision": decision}),
            ("until", {"type": "context"})]


def _bye() -> list[tuple]:
    return [("send", {"type": "bye"}), ("eof",)]


def _hdr(argv: list[str], llm: list[dict], note: str, **extra) -> dict:
    return {"transcript": 1, "argv": argv, "llm": llm, "note": note, **extra}


def _acp_open() -> list[tuple]:
    caps = {"protocolVersion": 1, "clientCapabilities": {}}
    return [("send", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": caps}), ("until", {"id": 1}),
            ("send", {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "<CWD>", "mcpServers": []}}),
            ("until", {"id": 2})]


def _acp_prompt(rid: int, text: str) -> list[tuple]:
    prompt = {"sessionId": SID, "prompt": [{"type": "text", "text": text}]}
    return [("send", {"jsonrpc": "2.0", "id": rid, "method": "session/prompt", "params": prompt}),
            ("until", {"id": rid})]


def _acp_close() -> list[tuple]:
    return [("send", {"jsonrpc": "2.0", "id": 90, "method": "session/close", "params": {"sessionId": SID}}),
            ("until", {"id": 90}),
            ("send", {"jsonrpc": "2.0", "id": 91, "method": "shutdown", "params": {}}), ("until", {"id": 91})]


def scenarios() -> dict[str, tuple[dict, list[tuple]]]:
    out: dict[str, tuple[dict, list[tuple]]] = {}
    out["jsonl_chat_tool_allow"] = (
        _hdr(JSONL, [ECHO, {"text": "All done."}], "ready, one prompt with a bash call, permission ask, allow_once, "
             "final answer, bye"),
        [("until", {"type": "ready"}), *_ask("allow_once"), *_bye()])
    out["jsonl_permission_deny"] = (
        _hdr(JSONL, [ECHO, {"text": "Not allowed."}], "the same call answered deny: no tool_start, the model still answers"),
        [("until", {"type": "ready"}), *_ask("deny"), *_bye()])
    out["jsonl_reset_and_model"] = (
        _hdr(JSONL, [{"text": "one"}, {"text": "two"}], "chat, reset, model switch (model and command forms), "
             "a bad line, a second chat on the new model"),
        [("until", {"type": "ready"}), *_chat("first"), ("send", {"type": "reset"}), ("until", {"type": "reset_ok"}),
         ("raw", "{not json"), ("until", {"type": "error"}),
         ("send", {"type": "model", "model": "other-model"}), ("until", {"type": "context", "model": "other-model"}),
         ("send", {"type": "command", "name": "model", "value": "third-model"}),
         ("until", {"type": "context", "model": "third-model"}),
         *_chat("second"), *_bye()])
    out["jsonl_errors"] = (
        _hdr(JSONL, [], "error paths: a line that is not JSON, JSON that is not an object, an unknown type, an "
             "empty chat (error and final), an unknown command and an empty model name"),
        [("until", {"type": "ready"}), ("raw", "this is not json"), ("until", {"type": "error"}),
         ("raw", "[1, 2]"), ("until", {"type": "error"}),
         ("send", {"type": "bogus"}), ("until", {"type": "error"}),
         ("send", {"type": "chat", "text": ""}), ("until", {"type": "final"}),
         ("send", {"type": "command", "name": "nope"}), ("until", {"type": "error"}),
         ("send", {"type": "model", "model": ""}), ("until", {"type": "error"}), *_bye()])
    out["jsonl_stop"] = (
        _hdr(JSONL, [{"hang": "partial"}], "stop during a streaming answer: the turn ends with final, bridge stays alive"),
        [("until", {"type": "ready"}), ("send", {"type": "chat", "text": "go on"}), ("until", {"type": "token"}),
         ("send", {"type": "stop"}), ("until", {"type": "context"}), *_bye()])
    out["jsonl_session_start"] = (
        _hdr(JSONL + ["--session", "contract-1"], [{"text": "remembered"}], "--session ID on a new session: ready "
             "carries the id; a chat is saved; the sessions command lists it"),
        [("until", {"type": "ready"}), *_chat("remember this"),
         ("send", {"type": "command", "name": "sessions"}), ("until", {"type": "sessions"}), *_bye()])
    out["jsonl_session_resume"] = (
        _hdr(JSONL + ["--session", "contract-1"], [{"text": "again"}], "--session ID of the session above: "
             "history event after ready", needs="jsonl_session_start"),
        [("until", {"type": "history"}), *_chat("and again"), *_bye()])
    out["jsonl_session_continue"] = (
        _hdr(JSONL + ["--continue"], [{"text": "third"}], "--continue picks the latest session of the folder",
             needs="jsonl_session_start"),
        [("until", {"type": "history"}), *_chat("once more"), *_bye()])
    out.update(_acp_scenarios())
    return out


def _acp_scenarios() -> dict[str, tuple[dict, list[tuple]]]:
    out: dict[str, tuple[dict, list[tuple]]] = {}
    out["acp_prompt_tool_permission"] = (
        _hdr(ACP, [ECHO, {"text": "All done."}], "initialize, session/new, a prompt whose bash call needs a "
             "permission question: today ACP answers deny itself (no session/request_permission on the wire), the "
             "tool_call is announced and ends failed, the model answers; close, shutdown", record_stderr=True),
        [*_acp_open(), *_acp_prompt(3, "run echo"), *_acp_close(), ("eof",)])
    out["acp_cancel"] = (
        _hdr(ACP, [{"hang": "partial"}], "session/cancel during a streaming prompt: stopReason cancelled"),
        [*_acp_open(),
         ("send", {"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                   "params": {"sessionId": SID, "prompt": [{"type": "text", "text": "go on"}]}}),
         ("until", {"method": "session/update"}),
         ("send", {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": SID}}),
         ("until", {"id": 3}), *_acp_close(), ("eof",)])
    out["acp_errors"] = (
        _hdr(ACP, [], "wire errors: unknown method, unknown session, empty prompt, ping"),
        [*_acp_open(),
         ("send", {"jsonrpc": "2.0", "id": 3, "method": "session/load", "params": {"sessionId": SID}}),
         ("until", {"id": 3}),
         ("send", {"jsonrpc": "2.0", "id": 4, "method": "session/prompt",
                   "params": {"sessionId": "sess_nope", "prompt": [{"type": "text", "text": "x"}]}}),
         ("until", {"id": 4}),
         ("send", {"jsonrpc": "2.0", "id": 5, "method": "session/prompt",
                   "params": {"sessionId": SID, "prompt": []}}), ("until", {"id": 5}),
         ("send", {"jsonrpc": "2.0", "id": 6, "method": "ping", "params": {}}), ("until", {"id": 6}),
         *_acp_close(), ("eof",)])
    return out
