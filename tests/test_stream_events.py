# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The in-process stream's 'context', 'permission' and 'permission_done' events (TUI plan step E2), on a scripted
fake LLM. No network; tools run in-process (``cli.unsafe_local_tools``)."""
import json

import pytest

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.runtime.embed import AgentEvent, Session
from tests.test_stream_characterisation import Script, _agent, _call, _kinds, _session, _text

PERMISSION_FIELDS = {"id", "tool", "kind", "summary", "detail", "args", "rule", "reason", "remember",
                     "remember_folder", "detail_format"}  # Gate A: detail_format is a deliberate addition


@pytest.fixture(autouse=True)
def _cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


class Answer:
    def __init__(self, decision):
        self.decision = decision
        self.requests = []

    def ask(self, request):
        self.requests.append(request)
        return self.decision


def _bash_events(asker=None, command="env echo e2-out"):
    script = Script(_call("bash", {"command": command}), _text("done"))
    kw = {"asker": asker} if asker is not None else {}
    return list(_agent(script, tools=["bash"], **kw).stream("run", events=True))


@pytest.mark.parametrize("decision, ok", [("allow_once", True), ("deny", False)])
def test_permission_then_done_before_the_tool_end(decision, ok):
    asker = Answer(decision)
    events = _bash_events(asker)
    kinds = _kinds(events)
    assert kinds.index("permission") < kinds.index("permission_done") < kinds.index("tool_end")
    assert kinds.count("permission") == kinds.count("permission_done") == 1
    perm = events[kinds.index("permission")]
    done = events[kinds.index("permission_done")]
    request = asker.requests[0]
    assert set(perm.data) == PERMISSION_FIELDS
    assert perm.data["id"] == request.id and perm.data["tool"] == "bash"
    assert perm.data["args"] == {"command": "env echo e2-out"}
    assert perm.name == "bash" and perm.text == request.summary
    assert done.data == {"id": request.id, "decision": decision}
    assert done.name == "bash"
    end = events[kinds.index("tool_end")]
    assert end.result.success is ok
    if ok:
        assert "e2-out" in json.dumps(end.result.result)


def test_default_deny_asker_also_reports_the_question():
    events = _bash_events()
    kinds = _kinds(events)
    assert kinds.index("permission") < kinds.index("permission_done") < kinds.index("tool_end")
    done = events[kinds.index("permission_done")]
    assert done.data["decision"] == "deny"


def test_failing_asker_reports_deny_and_the_call_is_denied():
    class Broken:
        def ask(self, request):
            raise OSError("ui gone")

    events = _bash_events(Broken())
    kinds = _kinds(events)
    assert events[kinds.index("permission_done")].data["decision"] == "deny"
    end = events[kinds.index("tool_end")]
    assert end.result.success is False and "asker failed" in end.result.error


def test_given_gate_keeps_its_own_asker_and_still_reports():
    cfg = Config({"liteLLM": {"base_url": "http://x", "api_key": "k"}, "cli": {"unsafe_local_tools": True}})
    inner = Answer("allow_once")
    gate = PermissionGate.from_config(cfg, asker=inner)
    session = _session(Script(_call("bash", {"command": "env echo g"}), _text("ok")), tools=["bash"], gate=gate,
                       config_overrides={"cli.unsafe_local_tools": True})
    events = list(session.stream("x"))
    assert len(inner.requests) == 1
    kinds = _kinds(events)
    assert events[kinds.index("permission_done")].data["decision"] == "allow_once"


def test_no_question_no_permission_events():
    events = list(_agent(Script(_text("hi"))).stream("x", events=True))
    assert "permission" not in _kinds(events) and "permission_done" not in _kinds(events)


def test_context_follows_each_final_and_matches_on_context():
    calls = []
    session = _session(Script(_text("a"), _text("b")), on_context=calls.append)
    for n in (1, 2):
        events = list(session.stream("q"))
        assert _kinds(events)[-2:] == ["final", "context"]
        ctx = events[-1]
        assert isinstance(ctx, AgentEvent) and ctx.text == "" and ctx.args is None
        assert ctx.data == calls[-1] and len(calls) == n
        assert {"used", "limit", "percent", "model", "source"} <= set(ctx.data)
        assert ctx.data["limit"] == 100000


def test_context_follows_error():
    events = list(_agent(Script(RuntimeError("down"))).stream("x", events=True))
    assert _kinds(events) == ["error", "context"]
    assert events[1].data["model"] == "fake"


def test_send_puts_nothing_anywhere_and_still_calls_on_context():
    calls = []
    session = _session(Script(_text("p")), on_context=calls.append)
    assert session.send("x") == "p"
    assert len(calls) == 1 and session._sink is None


def test_tool_start_args_without_internal_keys_but_user_callback_unchanged():
    raw = []
    session = _session(Script(_call("fileops", {"operation": "list", "path": "."}), _text("ok")),
                       tools=["fileops"], on_tool_start=lambda n, a: raw.append(dict(a)),
                       config_overrides={"cli.unsafe_local_tools": True})
    events = list(session.stream("x"))
    start = next(e for e in events if e.kind == "tool_start")
    assert start.args == {"operation": "list", "path": "."}
    assert {"_role", "_agent_id"} <= set(raw[0])


def test_str_enum_answer_still_allows_and_event_shows_its_value():
    import enum

    class Decision(str, enum.Enum):
        ALLOW = "allow_once"

    events = _bash_events(Answer(Decision.ALLOW))
    kinds = _kinds(events)
    assert events[kinds.index("permission_done")].data["decision"] == "allow_once"
    assert events[kinds.index("tool_end")].result.success is True


def test_non_str_answer_that_prints_allow_once_is_denied():
    class Fake:
        def __str__(self):
            return "allow_once"

    events = _bash_events(Answer(Fake()))
    assert next(e for e in events if e.kind == "tool_end").result.success is False


def test_shared_gate_no_double_wrap_and_no_cross_session_events():
    import threading

    cfg = Config({"liteLLM": {"base_url": "http://x", "api_key": "k"}, "cli": {"unsafe_local_tools": True}})
    inner = Answer("allow_once")
    gate = PermissionGate.from_config(cfg, asker=inner)
    over = {"cli.unsafe_local_tools": True}
    release, waiting = threading.Event(), threading.Event()

    def held_reply():
        waiting.set()
        release.wait(10)
        yield from _text("idle")

    first = _session(Script(_call("bash", {"command": "env echo a"}), _text("ok")), tools=["bash"], gate=gate,
                     config_overrides=over)
    second = _session(Script(held_reply()), tools=["bash"], gate=gate, config_overrides=over)
    assert gate.asker.inner is inner  # the second Session unwrapped the first one's wrapper, then wrapped once
    idle = []
    other = threading.Thread(target=lambda: idle.extend(second.stream("x")))
    other.start()
    assert waiting.wait(10)  # the second Session is mid-turn while the first one asks
    events = list(first.stream("x"))
    release.set()
    other.join(10)
    assert _kinds(events).count("permission") == _kinds(events).count("permission_done") == 1
    assert _kinds(idle) == ["token", "final", "context"]
    assert len(inner.requests) == 1
