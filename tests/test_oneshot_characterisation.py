# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of ``runtime.oneshot.run_oneshot`` (cleanup plan step 11, written before it was split), in
process with a fake agent loop: input sources and their errors, sessions, output sinks, streaming / buffered /
JSON output, tool callbacks, denials, interrupts, loop errors, write errors and the MCP close."""

from __future__ import annotations

import io
import json
import types

import pytest

from runtime import oneshot
from runtime.oneshot import Options


class _Cfg:
    def __init__(self, data=None):
        self.data = {"liteLLM.model": "fake-m", **(data or {})}

    def get(self, key, default=None):
        return self.data.get(key, default)


class _Loop:
    """Stands in for AgentLoop: streams ``tokens``, reports ``tools``, then returns ``answer`` or raises."""

    def __init__(self, script, kw):
        self.script, self.kw = script, kw
        self.system_prompt = "S"
        self.system_prompt_no_tools = "N"
        self.state = types.SimpleNamespace(messages=[])
        self.closed = False
        self.prompts = []

    def run(self, prompt):
        self.prompts.append(prompt)
        for tok in self.script.get("tokens", []):
            self.kw["on_token"](tok)
        for name, error in self.script.get("tools", []):
            self.kw["on_tool_start"](name, {"a": 1, "_hidden": 2})
            self.kw["on_tool_end"](types.SimpleNamespace(error=error))
        self.state.messages = self.state.messages + [{"role": "assistant", "content": "x"}]
        if "raise" in self.script:
            raise self.script["raise"]
        return self.script.get("answer", "")

    def close_mcp(self):
        self.closed = True


@pytest.fixture
def run(monkeypatch, tmp_path):
    made = []

    def go(opts, script=None, config=None, stdin="", llm_factory=None, fail_create=None):
        def create(config, **kw):
            if fail_create:
                raise fail_create
            loop = _Loop(script or {}, kw)
            made.append((loop, kw))
            return loop
        monkeypatch.setattr(oneshot, "create_agent_loop", create)
        out, err = io.StringIO(), io.StringIO()
        code = oneshot.run_oneshot(config or _Cfg(), opts, llm_factory=llm_factory,
                                   stdin=io.StringIO(stdin) if isinstance(stdin, str) else stdin,
                                   stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue().replace(str(tmp_path), "<TMP>"), made
    return go


def test_streamed_answer_and_prompt_sources(run, tmp_path):
    code, out, err, made = run(Options(text="hi"), {"tokens": ["a", "", "b"], "answer": "ignored"})
    assert (code, out, err) == (0, "ab\n", "")
    loop, kw = made[-1]
    assert loop.prompts == ["hi"] and loop.closed and kw["asker"] is None and "tool_names" not in kw
    f = tmp_path / "in.txt"
    f.write_bytes("﻿file text".encode("utf-8"))
    run(Options(text="q", input_file=str(f)), {"answer": "A"})
    assert made[-1][0].prompts == ["q\n\nfile text"]
    run(Options(input_file="-"), {"answer": "A"}, stdin="from stdin\n")
    assert made[-1][0].prompts == ["from stdin"]


def test_input_errors(run, tmp_path):
    assert run(Options(input_file=str(tmp_path / "nope.txt")))[:2] == (2, "")
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"\xff\xfe\xfa")
    code, out, err, _ = run(Options(input_file=str(bad)))
    assert code == 2 and "not UTF-8 text" in err
    code, _, err, _ = run(Options(text="x", system="@" + str(tmp_path / "gone.txt")))
    assert code == 2 and "cannot read input" in err
    code, _, err, _ = run(Options())
    assert code == 2 and "nothing to do: give -i TEXT, -f FILE, or pipe text on stdin" in err
    code, _, err, _ = run(Options(text="x", session="../bad id"))
    assert code == 2 and err


def test_system_prompt_and_no_tools(run, tmp_path):
    sysfile = tmp_path / "sys.txt"
    sysfile.write_text("from file", encoding="utf-8")
    loop, _ = run(Options(text="x", system="extra"), {"answer": "A"})[3][-1]
    assert loop.system_prompt == "S\n\nextra" and loop.system_prompt_no_tools == "N\n\nextra"
    loop, kw = run(Options(text="x", system="@" + str(sysfile), no_tools=True), {"answer": "A"})[3][-1]
    assert loop.system_prompt == "S\n\nfrom file" and kw["tool_names"] == []
    _, kw = run(Options(text="x", no_tools=True), {"answer": "A"}, config=_Cfg({"mcp.servers": {"s": {}}}))[3][-1]
    assert kw["tool_names"] == ["mcp__*"]


def test_buffered_json_and_tools(run):
    script = {"tokens": ["p", "q"], "tools": [("bash", None), ("fileops", "Permission denied: no"),
                                              ("x", "other error")], "answer": "pq"}
    code, out, err, _ = run(Options(text="x", buffered=True), script)
    assert code == 3 and out == "pq\n" and "denied: Permission denied: no" in err
    code, out, _, _ = run(Options(text="x", as_json=True, verbosity=2), script)
    data = json.loads(out)
    assert code == 3 and data["ok"] is True and data["response"] == "pq" and data["model"] == "fake-m"
    assert data["tools"] == ["bash", "fileops", "x"] and data["denied"] == ["Permission denied: no"]
    assert data["error"] is None and data["session"] is None and isinstance(data["seconds"], float)
    code, out, _, _ = run(Options(text="x"), {"answer": "only returned"})
    assert (code, out) == (0, "only returned\n")
    code, out, _, _ = run(Options(text="x"), {"tokens": ["ends\n"]})
    assert (code, out) == (0, "ends\n")
    code, out, _, _ = run(Options(text="x"), {})
    assert (code, out) == (0, "")


def test_errors_interrupts_and_close(run):
    code, out, err, made = run(Options(text="x"), {"tokens": ["part"], "raise": RuntimeError("model down")})
    assert code == 1 and out == "part\n" and "model down" in err and made[-1][0].closed
    code, out, _, _ = run(Options(text="x"), {"raise": RuntimeError("quiet")})
    assert (code, out) == (1, "")
    code, out, _, _ = run(Options(text="x", as_json=True), {"raise": RuntimeError("boom")})
    data = json.loads(out)
    assert code == 1 and data["ok"] is False and data["error"] == "boom"
    code, out, _, _ = run(Options(text="x"), {"tokens": ["t"], "raise": KeyboardInterrupt()})
    assert (code, out) == (130, "t\n")
    code, out, err, _ = run(Options(text="x"), fail_create=ValueError("no loop"))
    assert (code, out) == (1, "") and "no loop" in err
    code, _, _, _ = run(Options(text="x"), {"tools": [("f", "Permission denied: z")], "raise": RuntimeError("e")})
    assert code == 1  # an error wins over a denial


def test_tuned_llm_wrapper(run):
    class LLM:
        def __init__(self):
            self.kw = None

        def chat_completion(self, *a, **kw):
            self.kw = kw
            return "R"
    llm = LLM()
    _, _, _, made = run(Options(text="x", temperature=0.5, max_tokens=9), {"answer": "A"}, llm_factory=lambda: llm)
    client = made[-1][1]["llm_client"]
    assert client.chat_completion([], stream=True) == "R" and llm.kw == {"stream": True, "temperature": 0.5,
                                                                        "max_tokens": 9}
    _, _, _, made = run(Options(text="x"), {"answer": "A"}, llm_factory=lambda: llm)
    assert made[-1][1]["llm_client"] is llm


def test_output_file(run, tmp_path):
    target = tmp_path / "out.txt"
    assert run(Options(text="x", output=str(target)), {"tokens": ["one"]})[:2] == (0, "")
    assert target.read_bytes() == b"one\n"
    run(Options(text="x", output=str(target), append=True), {"answer": "two\r\n"})
    assert target.read_bytes() == b"one\ntwo\r\n"
    target.unlink()
    assert run(Options(text="x", output=str(target)), {"raise": RuntimeError("e")})[0] == 1
    assert not target.exists()  # never created by a run that wrote nothing
    code, _, err, _ = run(Options(text="x", output=str(tmp_path)), {"answer": "A"})
    assert code == 2 and "not a writable file path" in err
    code, _, err, _ = run(Options(text="x", output=str(tmp_path / "no" / "dir" / "f.txt")), {"answer": "A"})
    assert code == 2 and "cannot open output file" in err


def test_write_error(run, monkeypatch):
    class Broken(io.StringIO):
        def write(self, text):
            raise OSError("disk full")

    def go(script):
        monkeypatch.setattr(oneshot, "create_agent_loop", lambda config, **kw: _Loop(script, kw))
        err = io.StringIO()
        code = oneshot.run_oneshot(_Cfg(), Options(text="x", buffered=True), stdout=Broken(), stderr=err,
                                   stdin=io.StringIO(""))
        return code, err.getvalue()
    code, err = go({"answer": "A"})
    assert code == 2 and "cannot write output: disk full" in err
    assert go({"answer": "A", "raise": KeyboardInterrupt()})[0] == 130


def test_session_store(run, monkeypatch, tmp_path):
    class Store:
        id = "sid-1"

        def __init__(self):
            self.appended, self.compact = [], []

        def load_messages(self):
            return [{"role": "user", "content": "old"}]

        def append_message(self, m):
            self.appended.append(m)

        def append_compact(self, ms):
            self.compact.append(ms)
    store = Store()
    monkeypatch.setattr(oneshot, "open_session", lambda config, session, cont: store)
    code, out, _, made = run(Options(text="x", as_json=True, continue_last=True), {"answer": "A"})
    assert code == 0 and json.loads(out)["session"] == "sid-1"
    assert store.appended == [{"role": "assistant", "content": "x"}] and store.compact == []
    run(Options(text="x"), {"raise": RuntimeError("e")})
    assert len(store.appended) == 2  # saved even when the run fails
