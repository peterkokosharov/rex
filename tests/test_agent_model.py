# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""TUI plan E4: ``api.Agent.set_model(name)`` and ``api.Agent.context_usage()`` on a fake LLM. The switch is the
same engine function as the JSONL bridge's ``model`` command (``context_status.switch_model``)."""
import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.core.agent.context_status import switch_model
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.runtime.embed import GatewayLLM

KEYS = {"used", "limit", "percent", "model", "source"}


class Script:
    """Fake chat callable: answers 'ok' and records the model of every request."""

    def __init__(self):
        self.models = []

    def __call__(self, body):
        self.models.append(body["model"])
        return iter([{"choices": [{"index": 0, "delta": {"content": "ok"}}]},
                     {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}])


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))


def _agent(script, window=None):
    return Agent(model="fake", llm_client=GatewayLLM(script, "fake", context_window=window),
                 config_overrides={"cli.unsafe_local_tools": True})


def test_set_model_changes_the_model_of_the_next_request():
    script = Script()
    agent = _agent(script)
    agent.run("one")
    agent.set_model("claude-sonnet-4-0")
    agent.run("two")
    assert script.models == ["fake", "claude-sonnet-4-0"]
    assert agent.model == "claude-sonnet-4-0"


def test_set_model_returns_the_status_against_the_new_window():
    agent = _agent(Script())
    status = agent.set_model("claude-sonnet-4-0")
    assert set(status) == KEYS
    assert status["model"] == "claude-sonnet-4-0" and status["limit"] == 200000
    assert status == agent.context_usage()


def test_context_usage_matches_the_context_event():
    agent = _agent(Script(), window=50000)
    events = list(agent.stream("hello", events=True))
    event = events[-1]
    assert event.kind == "context"
    usage = agent.context_usage()
    assert set(usage) == KEYS
    assert usage == {k: event.data[k] for k in KEYS}
    assert usage["limit"] == 50000 and usage["model"] == "fake" and usage["used"] > 0


def test_context_usage_has_no_side_effects():
    seen = []
    agent = _agent(Script())
    agent._session._user_on_context = seen.append
    agent.context_usage()
    assert seen == []


def test_empty_name_raises_and_changes_nothing():
    script = Script()
    agent = _agent(script)
    with pytest.raises(ValueError, match="empty model name"):
        agent.set_model("")
    agent.run("x")
    assert agent.model == "fake" and script.models == ["fake"]


def test_failed_estimate_still_switches_and_raises(monkeypatch):
    script = Script()
    agent = _agent(script)

    def boom():
        raise RuntimeError("no table")
    monkeypatch.setattr(agent._session.loop, "report_context", boom)
    with pytest.raises(RuntimeError, match="context estimate failed: no table"):
        agent.set_model("other")
    agent.run("x")
    assert script.models == ["other"]


def test_switch_model_on_a_bare_object():
    cfg = Config({"liteLLM": {"model": "a"}})
    assert switch_model(object(), cfg, "b") == {"model": "b", "context": None, "error": None}
    assert cfg.get("liteLLM.model") == "b"


# --- E4 review S1: set_model during a turn ---------------------------------------------------------------------

def _blocking_script(release, started, models):
    def chat(body):
        models.append(body["model"])
        started.set()
        assert release.wait(10)
        return iter([{"choices": [{"index": 0, "delta": {"content": "ok"}}]},
                     {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}])
    return chat


def test_set_model_during_a_stream_applies_between_turns():
    import threading
    release, started, models = threading.Event(), threading.Event(), []
    agent = _agent(_blocking_script(release, started, models))
    contexts = []
    session = agent._session
    session._user_on_context = contexts.append
    loop = session.loop
    warned_before = loop._ctx_warned
    gen = agent.stream("one", events=True)
    first = []
    worker = threading.Thread(target=lambda: first.extend(gen))
    worker.start()
    assert started.wait(10)
    status = agent.set_model("claude-sonnet-4-0")
    # recorded, not applied: the running turn keeps its model, nothing on the turn's state is touched
    assert status["model"] == "claude-sonnet-4-0" and status["limit"] == 200000 and set(status) == KEYS
    assert loop.llm.default_model == "fake" and agent.model == "fake"
    assert contexts == [] and session._last_context is None and loop._ctx_warned == warned_before
    release.set()
    worker.join(10)
    assert first[-1].kind == "context" and first[-1].data["model"] == "claude-sonnet-4-0"  # switched at the end
    assert agent.model == "claude-sonnet-4-0" and loop.llm.default_model == "claude-sonnet-4-0"
    agent.run("two")
    assert models == ["fake", "claude-sonnet-4-0"]


def test_set_model_during_send_applies_after_it():
    import threading
    release, started, models = threading.Event(), threading.Event(), []
    agent = _agent(_blocking_script(release, started, models))
    worker = threading.Thread(target=agent.run, args=("one",))
    worker.start()
    assert started.wait(10)
    agent.set_model("other")
    assert agent.model == "fake"
    release.set()
    worker.join(10)
    assert agent.model == "other"
    agent.run("two")
    assert models == ["fake", "other"]


def test_set_model_between_turns_is_immediate_and_last_request_wins():
    import threading
    release, started, models = threading.Event(), threading.Event(), []
    agent = _agent(_blocking_script(release, started, models))
    release.set()
    agent.set_model("m1")
    assert agent.model == "m1"
    started.clear()
    release.clear()
    worker = threading.Thread(target=agent.run, args=("x",))
    worker.start()
    assert started.wait(10)
    agent.set_model("m2")
    agent.set_model("m3")
    release.set()
    worker.join(10)
    assert models == ["m1"] and agent.model == "m3"


# --- Gate A review F1 + nit: a failing deferred switch never hangs; no switch races a turn start -------------

def _session_with_bad_notice(chat):
    from ai_runtime_rex.runtime.embed import Session

    def bad_notice(severity, text):
        raise RuntimeError("ui callback broke")
    return Session(model="fake", llm_client=GatewayLLM(chat, "fake"), quiet=True, on_notice=bad_notice,
                   install_signal_handler=False, config_overrides={"cli.unsafe_local_tools": True})


def _fail_report():
    raise OSError("probe down")


def test_failing_deferred_switch_and_notice_callback_do_not_hang_the_stream():
    import threading
    release, started, models = threading.Event(), threading.Event(), []
    session = _session_with_bad_notice(_blocking_script(release, started, models))
    kinds = []
    consumer = threading.Thread(target=lambda: kinds.extend(e.kind for e in session.stream("hi")), daemon=True)
    consumer.start()
    assert started.wait(10)
    session.set_model("other")
    session.loop.report_context = _fail_report  # the deferred switch's estimate fails -> notice -> callback raises
    release.set()
    consumer.join(10)
    assert not consumer.is_alive()
    assert kinds == ["token", "final", "notice"]
    assert session._cfg.get("liteLLM.model") == "other"  # the switch itself happened


def test_failing_deferred_switch_does_not_hide_the_send_result():
    import threading
    release, started, models = threading.Event(), threading.Event(), []
    session = _session_with_bad_notice(_blocking_script(release, started, models))
    result = []
    worker = threading.Thread(target=lambda: result.append(session.send("hi")))
    worker.start()
    assert started.wait(10)
    session.set_model("other")
    session.loop.report_context = _fail_report
    release.set()
    worker.join(10)
    assert result == ["ok"]


def test_a_turn_waits_for_a_running_switch():
    import threading
    import time
    order = []
    agent = _agent(lambda body: (order.append("request " + body["model"]), Script()(body))[1])
    loop = agent._session.loop
    in_switch, real_report = threading.Event(), loop.report_context

    def slow_report():
        in_switch.set()
        time.sleep(0.3)
        status = real_report()
        order.append("switch done")
        return status
    loop.report_context = slow_report
    switcher = threading.Thread(target=agent.set_model, args=("m2",))
    switcher.start()
    assert in_switch.wait(10)
    agent.run("x")  # starts while the switch is still running: waits for it
    switcher.join(10)
    assert order[:2] == ["switch done", "request m2"]


def test_on_context_may_call_set_model_without_deadlock():
    """The switch lock is re-entrant: a context callback that switches the model again does not hang."""
    import threading
    agent = _agent(Script())
    session = agent._session
    calls = []

    def on_context(status):
        calls.append(status["model"])
        if status["model"] == "m1":
            agent.set_model("m2")  # nested switch from inside report_context
    session._user_on_context = on_context
    worker = threading.Thread(target=agent.set_model, args=("m1",), daemon=True)
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    assert calls == ["m1", "m2"] and agent.model == "m2"
