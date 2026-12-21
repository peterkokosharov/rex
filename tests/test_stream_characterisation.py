# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Characterisation of the in-process event stream (``api.Agent.stream(events=True)``, ``Session.stream``,
``AgentLoop`` callbacks) on a scripted fake LLM. No network. Pins today's behaviour, quirks included, before the
TUI plan's engine changes (E2-E5) touch it. Changed deliberately by E2: a 'context' event follows each
'final' / 'error'; permission questions appear as 'permission' / 'permission_done'; tool_start.args has no
loop-internal keys. Changed deliberately by E3: an interrupt during a stream gives a 'notice' event."""
import json
import threading

import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.core.agent.gate import PermissionRequest
from ai_runtime_rex.runtime.embed import AgentEvent, GatewayLLM, Session

ENDPOINT = {"base_url": "http://x", "api_key": "k"}


def _text(*parts):
    """A streamed text reply: one chunk per part, then stop."""
    chunks = [{"choices": [{"index": 0, "delta": {"content": p}}]} for p in parts]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    return chunks


def _call(name, args, call_id="c1"):
    """A streamed reply that is one tool call."""
    tc = {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return [{"choices": [{"index": 0, "delta": {"tool_calls": [tc]}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]


class Script:
    """Fake chat callable: one scripted reply (chunk iterable, or an Exception to raise) per request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.bodies = []

    def __call__(self, body):
        self.bodies.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return iter(reply)


def _llm(script):
    return GatewayLLM(script, "fake", context_window=100000)


def _agent(script, **kw):
    kw.setdefault("tools", [])
    kw.setdefault("config_overrides", {"cli.unsafe_local_tools": True})  # tools run in-process, no guard binary
    return Agent(model="fake", llm_client=_llm(script), **kw)


def _session(script, **kw):
    kw.setdefault("tools", [])
    return Session(endpoint=ENDPOINT, model="fake", llm_client=_llm(script), quiet=True,
                   install_signal_handler=False, **kw)


@pytest.fixture(autouse=True)
def _cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _kinds(events):
    return [e.kind for e in events]


def test_plain_answer_event_order_and_payload():
    events = list(_agent(Script(_text("Hel", "lo ", "world"))).stream("hi", events=True))
    assert all(isinstance(e, AgentEvent) for e in events)
    tokens = [e for e in events if e.kind == "token"]
    assert "".join(t.text for t in tokens) == "Hello world"
    assert all(t.name == "" and t.args is None and t.result is None for t in tokens)
    assert _kinds(events) == ["token"] * len(tokens) + ["final", "context"]  # E2: context after final
    final = events[-2]
    assert final.text == "Hello world"
    assert final.name == "" and final.args is None and final.result is None


def test_stream_without_events_yields_only_token_text():
    assert list(_agent(Script(_text("a", "b"))).stream("hi")) == ["a", "b"]


def test_tool_call_order_and_payload(tmp_path):
    (tmp_path / "f.txt").write_text("secret-content", encoding="utf-8")
    script = Script(_call("fileops", {"operation": "read", "path": "f.txt"}), _text("done"))
    events = list(_agent(script, tools=["fileops"]).stream("read it", events=True))
    assert _kinds(events) == ["tool_start", "tool_end", "token", "final", "context"]  # E2: context after final
    start, end = events[0], events[1]
    assert start.name == "fileops"
    assert start.args["operation"] == "read" and start.args["path"] == "f.txt"
    # E2: the loop's internal keys (_role, _agent_id) are stripped from the args the stream hands out.
    assert set(start.args) == {"operation", "path"}
    assert end.name == "fileops"
    assert end.args is None and end.text == ""
    assert end.result.tool_name == "fileops" and end.result.success is True
    assert "secret-content" in json.dumps(end.result.result)
    assert events[-2].text == "done"
    # The tool result went back to the model in the second request.
    assert any(m.get("role") == "tool" for m in script.bodies[1]["messages"])


def test_text_before_a_tool_call_is_followed_by_a_separator_token():
    script = Script(
        [{"choices": [{"index": 0, "delta": {"content": "Looking"}}]}] + _call("fileops", {"operation": "list", "path": "."}),
        _text("ok"),
    )
    events = list(_agent(script, tools=["fileops"]).stream("list files", events=True))
    assert _kinds(events)[:4] == ["token", "token", "tool_start", "tool_end"]
    assert [e.text for e in events[:2]] == ["Looking", "\n\n"]


def test_unknown_tool_gives_tool_end_without_tool_start():
    events = list(_agent(Script(_call("nosuchtool", {}), _text("sorry"))).stream("go", events=True))
    kinds = _kinds(events)
    assert "tool_start" not in kinds and kinds[-2:] == ["final", "context"]
    end = next(e for e in events if e.kind == "tool_end")
    assert end.name == "nosuchtool" and end.result.success is False
    assert "Unknown tool" in end.result.error


def test_denied_tool_default_asker_emits_start_then_failed_end():
    script = Script(_call("bash", {"command": "env echo hi"}), _text("denied, ok"))
    events = list(_agent(script, tools=["bash"]).stream("run echo", events=True))
    kinds = _kinds(events)
    assert kinds.index("tool_start") < kinds.index("tool_end") < kinds.index("final")
    end = next(e for e in events if e.kind == "tool_end")
    assert end.result.success is False and end.result.error  # reason text is not pinned


def test_asker_is_called_on_the_worker_thread_and_allow_runs_the_tool():
    seen = {}

    class Asker:
        def ask(self, request: PermissionRequest) -> str:
            seen["thread"] = threading.current_thread().name
            seen["request"] = request
            return "allow_once"

    script = Script(_call("bash", {"command": "env echo hello-from-bash"}), _text("done"))
    events = list(_agent(script, tools=["bash"], asker=Asker()).stream("run echo", events=True))
    assert seen["thread"] == "rex-session" != threading.current_thread().name
    assert isinstance(seen["request"], PermissionRequest) and seen["request"].tool == "bash"
    kinds = _kinds(events)
    assert kinds.index("tool_start") < kinds.index("tool_end")
    end = next(e for e in events if e.kind == "tool_end")
    assert end.result.success is True and "hello-from-bash" in json.dumps(end.result.result)
    # E2: the question and its answer reach the stream (shapes pinned in test_stream_events.py).
    assert set(kinds) <= {"token", "tool_start", "tool_end", "permission", "permission_done", "final", "context"}


def test_asker_deny_makes_a_failed_tool_end():
    class Asker:
        def ask(self, request):
            return "deny"

    script = Script(_call("bash", {"command": "env echo no"}), _text("ok"))
    events = list(_agent(script, tools=["bash"], asker=Asker()).stream("x", events=True))
    assert next(e for e in events if e.kind == "tool_end").result.success is False


def test_llm_error_becomes_error_event_and_is_last():
    events = list(_agent(Script(RuntimeError("backend down"))).stream("hi", events=True))
    assert _kinds(events) == ["error", "context"]  # E2: context after error
    assert events[0].text == "backend down"
    assert events[0].name == "" and events[0].args is None and events[0].result is None


def test_llm_error_after_tool_keeps_earlier_events():
    events = list(_agent(Script(_call("nosuchtool", {}), RuntimeError("boom"))).stream("go", events=True))
    assert _kinds(events) == ["tool_end", "error", "context"]  # E2: context after error
    assert events[-2].text == "boom"


def test_llm_error_raises_without_events_flag():
    with pytest.raises(RuntimeError, match="backend down"):
        list(_agent(Script(RuntimeError("backend down"))).stream("hi"))


def test_empty_model_reply_is_an_error_event():
    events = list(_agent(Script(_text())).stream("hi", events=True))
    assert _kinds(events) == ["error", "context"]  # E2: context after error
    assert "empty response" in events[0].text


def test_run_raises_on_error():
    with pytest.raises(RuntimeError, match="backend down"):
        _agent(Script(RuntimeError("backend down"))).run("hi")


def test_agent_usable_after_an_error():
    agent = _agent(Script(RuntimeError("once"), _text("fine")))
    assert _kinds(list(agent.stream("a", events=True))) == ["error", "context"]  # E2: context after error
    assert agent.run("b") == "fine"


def _slow_stream(release, started):
    """Chunks that wait for ``release`` after the first one."""
    yield {"choices": [{"index": 0, "delta": {"content": "first"}}]}
    started.set()
    release.wait(5)
    for part in ("second", "third", "fourth"):
        yield {"choices": [{"index": 0, "delta": {"content": part}}]}
    yield {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}


def test_early_break_interrupts_the_loop_and_ends_the_worker():
    release, started = threading.Event(), threading.Event()
    script = Script(_slow_stream(release, started))
    agent = _agent(script)
    gen = agent.stream("long", events=True)
    first = next(gen)
    assert first.kind == "token" and first.text == "first"
    assert started.wait(5)
    release.set()
    gen.close()  # same as break: the finally block interrupts and joins the worker
    assert not any(t.name == "rex-session" and t.is_alive() for t in threading.enumerate())
    assert agent._session.loop.interrupt_requested() is True
    assert agent._session._sink is None
    # The conversation stays valid and the agent usable.
    script.replies.append(_text("again"))
    assert agent.run("next") == "again"


def test_interrupt_from_another_thread_ends_with_final_interrupted_text():
    release, started = threading.Event(), threading.Event()
    agent = _agent(Script(_slow_stream(release, started)))
    gen = agent.stream("long", events=True)
    events = [next(gen)]
    assert started.wait(5)
    agent.interrupt()
    release.set()
    events.extend(gen)
    assert _kinds(events)[-2:] == ["final", "context"]  # E2: context after final
    assert events[-2].text == "[Interrupted by the user]"
    assert "error" not in _kinds(events)
    assert "".join(e.text for e in events if e.kind == "token") == "first"  # no token after the stop


def test_interrupt_during_the_gate_cancels_the_tool_call():
    holder = {}

    class Asker:
        def ask(self, request):
            holder["agent"].interrupt()
            return "allow_once"

    agent = _agent(Script(_call("bash", {"command": "env echo never"})), tools=["bash"], asker=Asker())
    holder["agent"] = agent
    events = list(agent.stream("x", events=True))
    # no tool_start, no tool_end; E2: the question and its answer, then context after final; E3: the interrupt
    # note is a 'notice' event (was stderr text, silenced by quiet)
    assert _kinds(events) == ["permission", "notice", "permission_done", "final", "context"]
    assert (events[1].text, events[1].data) == ("Interrupted", {"severity": "info"})
    assert events[3].text == "[Interrupted by the user]"


def test_second_stream_continues_the_conversation_and_clears_the_sink():
    script = Script(_text("one"), _text("two"))
    agent = _agent(script)
    assert list(agent.stream("a", events=True))[-2].text == "one"  # E2: [-1] is context
    assert agent._session._sink is None
    assert list(agent.stream("b", events=True))[-2].text == "two"
    assert [m["content"] for m in script.bodies[1]["messages"] if m["role"] == "user"] == ["a", "b"]


def test_on_context_is_called_after_each_turn_and_also_reaches_the_stream():
    calls = []
    session = _session(Script(_text("x"), _text("y")), on_context=calls.append)
    assert _kinds(list(session.stream("a"))) == ["token", "final", "context"]  # E2: context in the stream
    assert len(calls) == 1
    assert set(calls[0]) >= {"used", "limit", "percent", "model", "source"}
    assert calls[0]["limit"] == 100000 and calls[0]["model"] == "fake"
    list(session.stream("b"))
    assert len(calls) == 2


def test_on_context_is_also_called_after_an_error():
    calls = []
    session = _session(Script(RuntimeError("e")), on_context=calls.append)
    assert _kinds(list(session.stream("a"))) == ["error", "context"]  # E2: context after error
    assert len(calls) == 1


def test_session_user_callbacks_fire_alongside_the_stream():
    tokens, starts, ends = [], [], []
    session = _session(Script(_call("nosuchtool", {}), _text("hi")), on_token=tokens.append,
                       on_tool_start=lambda n, a: starts.append(n), on_tool_end=ends.append)
    events = list(session.stream("go"))
    assert tokens == [e.text for e in events if e.kind == "token"] == ["hi"]
    assert starts == [] and len(ends) == 1


def test_send_returns_final_text_and_leaves_no_sink():
    session = _session(Script(_text("plain")))
    assert session.send("hi") == "plain"
    assert session._sink is None


def test_stream_worker_is_a_daemon_thread_named_rex_session():
    names = {}

    def chat(body):
        t = threading.current_thread()
        names["name"], names["daemon"] = t.name, t.daemon
        return iter(_text("x"))

    list(_agent(chat).stream("hi", events=True))
    assert names == {"name": "llm-stream", "daemon": True}  # the chat call runs on the interruptible reader (#3 of the 2026-11-30 review)
