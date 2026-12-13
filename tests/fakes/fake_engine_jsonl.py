# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""A scripted ``--jsonl`` engine for the ``rex cli`` tests. It speaks the wire format of
``ai_runtime_rex/core/cli/jsonl_bridge.py`` and answers by the TEXT of the chat message:

    hello   two tokens, final, context 42 %
    tool    tool_start (bash, ls), tool_end ok, final
    toolfail  tool_start, tool_end not ok
    ask     permission perm-1, waits for the reply; allow -> tool_start/tool_end, deny -> token "denied"; final
    pause   one token, 0.6 s later final
    slow    one token, then waits for ``stop`` (then final) or ``bye``
    boom    error event, then final (as the real bridge does after a failed chat)
    lateerr one token, error (a notice only), 0.6 s later final
    anything else   final "echo: <text>"

Every line it receives is appended to the file in env FAKE_ENGINE_LOG, first a line {"pid": N, "argv": [...]}.
FAKE_ENGINE_DEAF=1: ``bye`` and a closed stdin are ignored (the parent must kill it). FAKE_ENGINE_DIE=1: exit 3 after
a line on stderr, before ``ready``. Stdlib only."""
import json
import os
import sys
import time

LOG = os.environ.get("FAKE_ENGINE_LOG")


def log(obj):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj) + "\n")


def emit(type_, /, **fields):
    sys.stdout.write(json.dumps({"type": type_, **fields}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def read():
    """The next message of the parent, or None at the end of stdin."""
    line = sys.stdin.readline()
    if not line:
        return None
    msg = json.loads(line)
    log(msg)
    return msg


def turn(text):
    if text == "hello":
        emit("token", text="Hello ")
        emit("token", text="world")
        emit("final", text="Hello world")
        emit("context", used=100, limit=1000, percent=42, model="fake-model", source="config")
    elif text.startswith("tool"):
        emit("tool_start", name="bash", args={"command": "ls -la"})
        emit("tool_end", ok=text == "tool", error=None if text == "tool" else "exit 1")
        emit("final", text="tool done")
    elif text == "ask":
        emit("permission", id="perm-1", tool="bash", kind="exec", summary="run a command", detail="rm -rf build",
             args={"command": "rm -rf build"}, rule=None, reason="commands always ask")
        reply = read()
        decision = (reply or {}).get("decision")
        if decision in ("allow_once", "allow_always"):
            emit("tool_start", name="bash", args={"command": "rm -rf build"})
            emit("tool_end", ok=True, error=None)
        else:
            emit("token", text="denied")
        emit("final", text="asked:" + str(decision))
    elif text == "pause":
        emit("token", text="pausing")
        time.sleep(0.6)
        emit("final", text="pausing")
    elif text == "slow":
        emit("token", text="working")
        while True:
            msg = read()
            if msg is None or msg.get("type") == "bye":
                return False
            if msg.get("type") == "stop":
                emit("final", text="working")
                return True
    elif text == "boom":
        emit("error", message="HTTP 502 from http://127.0.0.1:4000/v1/chat/completions: backend is down")
        emit("final", text="")
    elif text == "lateerr":
        emit("token", text="partial")
        emit("error", message="unknown permission id: perm-9")
        time.sleep(0.6)
        emit("final", text="partial")
    else:
        emit("final", text="echo: " + text)
    return True


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):  # as the real bridge: UTF-8, not the Windows ANSI code page
        stream.reconfigure(encoding="utf-8", errors="replace")
    log({"pid": os.getpid(), "argv": sys.argv[1:]})
    if os.environ.get("FAKE_ENGINE_DIE") == "1":
        sys.stderr.write("ValueError: liteLLM.api_key is not set in the configuration\n")
        sys.exit(3)
    deaf = os.environ.get("FAKE_ENGINE_DEAF") == "1"
    emit("ready", model="fake-model")
    while True:
        msg = read()
        if msg is None:
            if deaf:
                time.sleep(60)
            break
        kind = msg.get("type")
        if kind == "bye":
            if deaf:
                continue
            emit("bye")
            break
        if kind == "chat":
            if turn(str(msg.get("text"))) is False:
                break
        elif kind == "reset":
            emit("reset_ok")


if __name__ == "__main__":
    main()
