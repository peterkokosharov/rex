# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""TUI plan E3: the engine's notes become ``notice`` events in-process (``LoopOptions.on_notice``,
``AgentEvent("notice", text, data={"severity": ...})``) and nothing reaches stderr; without ``on_notice`` the CLI
output stays as pinned in ``tests/test_notice_characterisation.py``."""
import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm.client import ChatMessage
from ai_runtime_rex.runtime.embed import GatewayLLM, Session

BAD_SIZE = "allow buffer off: allow buffer size must be a whole number 0..1000000, not 'lots'"
TRUNCATED = "response truncated at the output token limit; asking the model to continue"


def _chunks(text, finish="stop"):
    return [{"choices": [{"index": 0, "delta": {"content": text}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)

    def __call__(self, body):
        return iter(self.replies.pop(0))


def _llm(script):
    return GatewayLLM(script, "fake", context_window=100000)


def _agent(script, **overrides):
    return Agent(model="fake", llm_client=_llm(script), config_overrides={"cli.unsafe_local_tools": True, **overrides})


def _notices(events):
    return [(e.text, e.data) for e in events if e.kind == "notice"]


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))
    monkeypatch.delenv("AI_REX_ALLOW_BUFFER", raising=False)


def test_agent_bad_allow_buffer_writes_nothing_to_stderr_and_yields_a_notice(capfd):
    agent = _agent(Script(_chunks("hi"), _chunks("again")), **{"permissions.allow_buffer_size": "lots"})
    events = list(agent.stream("q", events=True))
    assert [e.kind for e in events] == ["notice", "token", "final", "context"]  # notices from the constructor first
    assert _notices(events) == [(BAD_SIZE, {"severity": "warning"})]
    assert _notices(agent.stream("q2", events=True)) == []  # said once
    assert capfd.readouterr().err == ""


def test_agent_unusable_buffer_folder_is_a_notice_too(monkeypatch, capfd):
    def broken(workspace, size, environ=None):
        raise OSError("state folder is read-only")
    monkeypatch.setattr("ai_runtime_rex.core.permissions.allow_buffer.get_buffer", broken)
    agent = _agent(Script(_chunks("hi")), **{"permissions.allow_buffer_size": 10})
    events = list(agent.stream("q", events=True))
    assert _notices(events) == [("allow buffer off: state folder is read-only", {"severity": "warning"})]
    assert agent._session.loop.gate.rules.errors == ["allow buffer off: state folder is read-only"]
    assert capfd.readouterr().err == ""


def test_truncation_note_is_a_notice_inside_the_turn(capfd):
    agent = _agent(Script(_chunks("half", "length"), _chunks(" rest")))
    events = list(agent.stream("q", events=True))
    assert [e.kind for e in events] == ["token", "notice", "token", "final", "context"]
    assert _notices(events) == [(TRUNCATED, {"severity": "info"})]
    assert events[-2].text == "half rest"
    assert capfd.readouterr().err == ""


def test_untrusted_agents_md_is_an_info_notice(tmp_path, capfd):
    (tmp_path / "AGENTS.md").write_text("be nice", encoding="utf-8")
    agent = _agent(Script(_chunks("hi")))
    (text, data), = _notices(agent.stream("q", events=True))
    assert data == {"severity": "info"} and text.startswith(str(tmp_path / "AGENTS.md") + " not loaded: ")
    assert capfd.readouterr().err == ""


def test_compaction_is_a_notice_without_brackets(capfd):
    agent = _agent(Script(_chunks("ok")), **{"agent.context_window": 2000})
    agent._session.loop.state.messages = [ChatMessage(role="user", content="old " * 4000),
                                          ChatMessage(role="assistant", content="old reply " * 500)]
    (text, data), = _notices(agent.stream("new question", events=True))
    assert data == {"severity": "info"}
    assert text.startswith("Context compacted: ") and text.endswith(", threshold 1800")
    assert capfd.readouterr().err == ""


def test_send_keeps_the_notice_for_the_next_stream():
    agent = _agent(Script(_chunks("half", "length"), _chunks(" rest"), _chunks("two")))
    assert agent.run("q") == "half rest"
    events = list(agent.stream("q2", events=True))
    assert events[0].kind == "notice" and events[0].text == TRUNCATED
    assert _notices(events) == [(TRUNCATED, {"severity": "info"})]


def test_early_break_leaves_no_interrupt_notice_for_the_next_stream():
    agent = _agent(Script(_chunks("a") + _chunks("b"), _chunks("next")))
    for _ in agent.stream("q", events=True):
        break
    assert _notices(agent.stream("q2", events=True)) == []


def test_plain_session_keeps_stderr_and_has_no_notice_events(capfd):
    session = Session(endpoint={"base_url": "http://x"}, model="fake", llm_client=_llm(
        Script(_chunks("half", "length"), _chunks(" rest"))), tools=[], install_signal_handler=False)
    assert _notices(session.stream("q")) == []
    assert capfd.readouterr().err == f"ai-rex: {TRUNCATED}\n"


def test_session_on_notice_callback_gets_the_notes_instead_of_stderr(capfd):
    seen = []
    session = Session(endpoint={"base_url": "http://x"}, model="fake", llm_client=_llm(
        Script(_chunks("half", "length"), _chunks(" rest"))), tools=[], install_signal_handler=False,
        on_notice=lambda severity, text: seen.append((severity, text)))
    events = list(session.stream("q"))
    assert seen == [("info", TRUNCATED)] and _notices(events) == [(TRUNCATED, {"severity": "info"})]
    assert capfd.readouterr().err == ""


def test_loop_on_notice_replaces_stderr_even_when_not_quiet(capfd):
    seen = []
    cfg = Config({"liteLLM": {"model": "fake"}, "cli": {"unsafe_local_tools": True},
                  "permissions": {"allow_buffer_size": "lots"}})
    loop = create_agent_loop(cfg, llm_client=_llm(Script()), tool_names=[], install_signal_handler=False,
                             on_notice=lambda severity, text: seen.append((severity, text)))
    loop.interrupt()
    loop.cancel()  # quiet by design: no second note
    assert seen == [("warning", BAD_SIZE), ("info", "Interrupted")]
    assert capfd.readouterr().err == ""


# --- review fixes of E3 (L1-L3) ------------------------------------------------------------------------------

def test_note_raised_while_the_stream_closes_is_dropped_but_reaches_the_callback():
    """L1: the worker of a closed stream raises a note after the close; it must not open the next stream."""
    import time
    seen = []
    holder = {}

    def late_reply(body):
        yield _chunks("a")[0]
        session = holder["s"]
        deadline = time.monotonic() + 5
        while not session._closing and time.monotonic() < deadline:  # wait until the caller closed the stream
            time.sleep(0.01)
        session.loop._note("late note")
        yield _chunks("b")[0]
        yield _chunks("", "stop")[1]

    replies = [late_reply, lambda body: iter(_chunks("next"))]
    session = Session(endpoint={"base_url": "http://x"}, model="fake", llm_client=_llm(
        lambda body: replies.pop(0)(body)), tools=[], quiet=True, install_signal_handler=False,
        on_notice=lambda severity, text: seen.append(text))
    holder["s"] = session
    for _ in session.stream("q"):
        break
    assert seen == ["late note"]
    assert _notices(session.stream("q2")) == []


def test_notices_racing_the_stream_start_are_neither_lost_nor_late():
    """L2: notes raised while a stream starts all arrive in that stream; none is left for the next one."""
    import threading
    count = 50  # below the pending cap (100): nothing may be dropped
    go, hammered = threading.Event(), threading.Event()

    def reply(body):
        assert hammered.wait(10)
        return iter(_chunks("ok"))

    agent = _agent(Script())
    session = agent._session
    session.loop.llm = _llm(reply)

    def hammer():
        go.wait(10)
        for i in range(count):
            session._on_notice("info", f"n{i}")
        hammered.set()

    worker = threading.Thread(target=hammer)
    worker.start()
    gen = session.stream("q")
    go.set()
    events = list(gen)
    worker.join()
    texts = [e.text for e in events if e.kind == "notice"]
    assert len(texts) + len(session._pending) == count
    assert sorted(texts) == sorted(f"n{i}" for i in range(count)) and not session._pending


def test_interrupt_between_turns_puts_no_notice_into_the_next_stream():
    """L3: a stop after the turn ended says nothing; during a stream it still gives the notice."""
    agent = _agent(Script(_chunks("one"), _chunks("two")))
    agent.run("q")
    agent.interrupt()
    events = list(agent.stream("q2", events=True))
    assert _notices(events) == []
