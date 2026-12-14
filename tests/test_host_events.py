#!/usr/bin/env python3

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Host events (docs/HOOKS.md): payloads, subscriber safety, compaction order, model_changed, re-injection."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.agent.context_status import switch_model
from ai_runtime_rex.core.agent.instructions import Instructions
from ai_runtime_rex.core.agent.startctx import REINJECT_MARK, build_start_context
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.hooks import HookEngine, HookEvent
from ai_runtime_rex.core.llm import ChatMessage
from ai_runtime_rex.core.session import SessionManager

RULE = "RULE-42: never touch the vault"


class _LLM:
    def __init__(self, model):
        self.default_model = model


def _loop(model="claude-sonnet-5-5", engine=None, window=0, hooks=None):
    data = {"liteLLM": {"base_url": "http://dummy:4000", "api_key": "dummy", "model": model}}
    if window:
        data["agent"] = {"context_window": window}
    if hooks:
        data["hooks"] = hooks
    session = MagicMock(spec=SessionManager)
    session.session_id = "sess-1"
    engine = engine or HookEngine()
    loop = create_agent_loop(Config(data), llm_client=_LLM(model), session_manager=session, tools=[],
                             hook_engine=engine)
    loop._instructions = Instructions(project=RULE)
    loop.system_prompt = loop._build_system_prompt(include_tools=True)
    return loop


def _record(engine, *events):
    seen = []
    engine.subscribe(list(events), lambda ctx: seen.append((ctx.event.value, ctx.payload)))
    return seen


def _fill(loop, n=40):
    for i in range(n):
        loop.state.messages.append(ChatMessage(role="user", content=f"question {i} " + "word " * 120))
        loop.state.messages.append(ChatMessage(role="assistant", content=f"answer {i} " + "word " * 120))
    loop.state.messages.append(ChatMessage(role="user", content="the last question"))


def test_session_start_fires_once_with_payload():
    engine = HookEngine()
    seen = _record(engine, HookEvent.SESSION_START)
    _loop(engine=engine)
    assert len(seen) == 1
    event, p = seen[0]
    assert event == "session_start" and p["session_id"] == "sess-1" and p["model"] == "claude-sonnet-5-5"
    assert p["cwd"] and p["host"] == "rex" and p["agent_id"] is None and p["source"] == "startup"


def test_prompt_fires_once_and_subscriber_error_does_not_break_the_turn():
    engine = HookEngine()
    seen = _record(engine, HookEvent.PROMPT)

    def broken(ctx):
        raise RuntimeError("subscriber bug")

    engine.subscribe([HookEvent.PROMPT, HookEvent.STOP], broken)
    loop = _loop(engine=engine)
    loop._get_llm_response = lambda: ChatMessage(role="assistant", content="hi")
    assert loop.run("hello there") == "hi"
    assert [(e, p["prompt"], p["turn"]) for e, p in seen] == [("prompt", "hello there", 1)]
    loop.stop()  # a failing stop subscriber does not raise either


def test_stop_fires_once():
    engine = HookEngine()
    seen = _record(engine, HookEvent.STOP)
    loop = _loop(engine=engine)
    loop.stop()
    loop.stop()
    assert [e for e, _ in seen] == ["stop"]


def test_compaction_order_and_payload_auto_and_manual():
    engine = HookEngine()
    seen = _record(engine, HookEvent.PRE_COMPACTION, HookEvent.POST_COMPACTION)
    loop = _loop(engine=engine, window=3000)
    _fill(loop)
    loop._compact_messages()
    assert [e for e, _ in seen] == ["pre_compaction", "post_compaction"]
    pre, post = seen[0][1], seen[1][1]
    assert pre["trigger"] == "auto" and pre["tokens_before"] > post["tokens_after"]
    assert pre["messages_before"] > post["messages_after"]
    seen.clear()
    _fill(loop, 6)
    assert loop.compact_now() is True
    assert [(e, p["trigger"]) for e, p in seen] == [("pre_compaction", "manual"), ("post_compaction", "manual")]


def test_no_compaction_no_events():
    engine = HookEngine()
    seen = _record(engine, HookEvent.PRE_COMPACTION, HookEvent.POST_COMPACTION)
    loop = _loop(engine=engine)
    loop.state.messages.append(ChatMessage(role="user", content="small"))
    loop._compact_messages()
    assert seen == []


def test_model_changed_on_command_recomputes_the_window():
    engine = HookEngine()
    seen = _record(engine, HookEvent.MODEL_CHANGED)
    loop = _loop(engine=engine)
    assert loop.context_window() == 200_000
    result = switch_model(loop, loop.config, "claude-opus-5-5[1m]")
    assert result["context"]["limit"] == 1_000_000
    assert len(seen) == 1
    p = seen[0][1]
    assert (p["from_model"], p["to_model"], p["source"]) == ("claude-sonnet-5-5", "claude-opus-5-5[1m]", "command")
    assert p["window"] == 1_000_000 and p["threshold"] == 400_000 and p["model"] == "claude-opus-5-5[1m]"
    assert loop.context_window() == 1_000_000 and loop.compact_threshold() == 400_000
    switch_model(loop, loop.config, "claude-opus-5-5[1m]")  # the same model again is no change
    assert len(seen) == 1


def test_model_changed_on_resume_with_another_model(tmp_path):
    from ai_runtime_rex.core.cli.jsonl_sessions import JsonlSessions
    engine = HookEngine()
    seen = _record(engine, HookEvent.MODEL_CHANGED)
    loop = _loop("claude-opus-5-5", engine=engine)
    sessions = JsonlSessions.__new__(JsonlSessions)
    sessions.config, sessions.error, sessions._loaded = loop.config, "", []
    store = MagicMock()
    store.load_messages.return_value = [ChatMessage(role="user", content="old")]
    store.meta.return_value = {"model": "claude-sonnet-5-5"}
    sessions.store = store
    sessions.attach(loop)
    assert [(p["from_model"], p["to_model"], p["source"]) for _, p in seen] == [
        ("claude-sonnet-5-5", "claude-opus-5-5", "resume")]


def test_start_context_is_reinjected_by_the_same_builder_after_every_compaction():
    loop = _loop(window=3000)
    at_start = build_start_context(loop)
    assert RULE in at_start and at_start in loop.system_prompt  # the prompt takes it from the same builder
    for _ in range(2):
        _fill(loop)
        loop._compact_messages()
        injected = [m for m in loop.state.messages if REINJECT_MARK in str(m.content)]
        assert len(injected) == 1  # replaced, never piled up
        assert injected[0].content.count(REINJECT_MARK) == 1
        assert injected[0].content.split(f"{REINJECT_MARK}\n", 1)[1] == at_start  # equal to the start text
        assert RULE in injected[0].content
        assert injected[0].content.startswith("[Context compacted:")  # merged into the note: one user message
        assert loop.state.messages[1].role != "user" or REINJECT_MARK not in str(loop.state.messages[1].content)
    assert loop.state.messages[-1].content == "the last question"


def test_manual_compact_also_reinjects():
    loop = _loop(window=3000)
    _fill(loop)
    assert loop.compact_now()
    assert build_start_context(loop) in loop.state.messages[0].content
    assert loop.state.messages[0].content.startswith("[Context compacted:")


def test_config_hook_command_gets_the_payload(tmp_path):
    out = tmp_path / "seen.jsonl"
    script = tmp_path / "hook.py"
    script.write_text(
        "import sys; open(sys.argv[1], 'a').write(sys.stdin.read() + '\\n')\n", encoding="utf-8")
    cmd = [sys.executable, str(script), str(out)]
    loop = _loop(hooks={"model_changed": [{"command": cmd}], "session_start": [{"command": ["no-such-hook-binary"]}]})
    switch_model(loop, loop.config, "claude-opus-5-5")
    payloads = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(payloads) == 1 and payloads[0]["event"] == "model_changed"
    assert payloads[0]["from_model"] == "claude-sonnet-5-5" and payloads[0]["session_id"] == "sess-1"


def test_unsubscribe_during_dispatch_skips_nobody():
    engine = HookEngine()
    order = []
    subs = []

    def first(ctx):
        order.append("first")
        subs[0].unsubscribe()

    subs.append(engine.subscribe([HookEvent.STOP], first))
    engine.subscribe([HookEvent.STOP], lambda ctx: order.append("second"))
    engine.trigger(HookEvent.STOP, session_id="s")
    engine.trigger(HookEvent.STOP, session_id="s")
    assert order == ["first", "second", "second"]


def test_session_start_subscriber_adds_start_context_that_survives_compaction():
    engine = HookEngine()
    engine.subscribe([HookEvent.SESSION_START], lambda ctx: "PLUGIN-RULE: ask the kernel first")
    loop = _loop(window=3000, engine=engine)
    loop.system_prompt = loop._build_system_prompt(include_tools=True)
    assert "PLUGIN-RULE" in build_start_context(loop) and "PLUGIN-RULE" in loop.system_prompt
    for _ in range(2):
        _fill(loop)
        loop._compact_messages()
        assert sum("PLUGIN-RULE" in str(m.content) for m in loop.state.messages) == 1


def test_old_session_end_publishes_a_stop_with_a_payload():
    import pytest
    engine = HookEngine()
    seen = _record(engine, HookEvent.STOP)
    with pytest.warns(DeprecationWarning):
        engine.session_end("s9")
    assert seen == [("stop", {"event": "stop", "host": "rex", "session_id": "s9"})]


def test_payload_masks_secrets_and_cuts_long_text():
    engine = HookEngine()
    seen = _record(engine, HookEvent.PROMPT)
    loop = _loop(engine=engine)
    loop._get_llm_response = lambda: ChatMessage(role="assistant", content="ok")
    loop.run("my key is sk-abcdefghijklmnopqrstuvwxyz0123456789 api_key=hunter2hunter2 " + "x" * 9000)
    text = seen[0][1]["prompt"]
    assert "hunter2hunter2" not in text and len(text) <= 4010


def test_event_hooks_default_to_a_short_timeout():
    from ai_runtime_rex.core.hooks.commands import CommandHookRunner
    r = CommandHookRunner.from_config({"stop": [{"command": ["x"]}], "pre_tool": [{"command": ["x"]}]})
    assert r.events["stop"][0].timeout == 3.0 and r.pre_tool[0].timeout == 10.0


def test_repl_model_command_publishes_model_changed(capsys):
    from runtime import repl_commands, repl_state
    engine = HookEngine()
    seen = _record(engine, HookEvent.MODEL_CHANGED)
    loop = _loop(engine=engine)
    repl_state._REPL_LOOP = loop
    try:
        assert repl_commands._cmd_model(loop.config, {"_0": "claude-opus-5-5[1m]"}) == 0
    finally:
        repl_state._REPL_LOOP = None
    assert [(p["from_model"], p["to_model"], p["source"], p["window"]) for _, p in seen] == [
        ("claude-sonnet-5-5", "claude-opus-5-5[1m]", "command", 1_000_000)]
    assert "Model: claude-opus-5-5[1m]" in capsys.readouterr().out


def test_repl_compact_command_and_main_publish_stop(monkeypatch):
    from runtime import __main__ as rt_main, repl_commands, repl_state
    engine = HookEngine()
    seen = _record(engine, HookEvent.STOP, HookEvent.PRE_COMPACTION)
    loop = _loop(engine=engine, window=3000)
    repl_state._REPL_LOOP = loop
    try:
        _fill(loop)
        assert repl_commands._cmd_compact(loop.config, {}) == 0
        monkeypatch.setattr(rt_main, "_run", lambda args, env_only: 0)
        monkeypatch.setattr(rt_main, "_subcommand", lambda argv: None)
        monkeypatch.setattr(sys, "argv", ["ai-rex", "-i", "x"])
        assert rt_main._main() == 0
    finally:
        repl_state._REPL_LOOP = None
    assert [e for e, _ in seen] == ["pre_compaction", "stop"]


def test_oneshot_publishes_stop_and_resume_model_change(monkeypatch):
    import io
    from runtime import oneshot
    from runtime.oneshot import Options
    engine = HookEngine()
    seen = _record(engine, HookEvent.STOP, HookEvent.MODEL_CHANGED)
    made = []

    def create(config, **kw):
        loop = _loop("claude-opus-5-5", engine=engine)
        made.append(loop)
        return loop

    store = MagicMock()
    store.load_messages.return_value = [ChatMessage(role="user", content="old")]
    store.meta.return_value = {"model": "claude-sonnet-5-5"}
    monkeypatch.setattr(oneshot, "create_agent_loop", create)
    monkeypatch.setattr(oneshot, "open_session", lambda *a, **k: store)
    monkeypatch.setattr(oneshot, "save_session", lambda *a, **k: None)
    cfg = Config({"liteLLM": {"base_url": "http://d:4000", "api_key": "d", "model": "claude-opus-5-5"}})
    def make(config, opts, llm_factory, run):
        loop = create(config)
        loop._get_llm_response = lambda: ChatMessage(role="assistant", content="ok")
        return loop

    monkeypatch.setattr(oneshot, "_make_loop", make)
    code = oneshot.run_oneshot(cfg, Options(text="hi", session="abc"), llm_factory=None, stdin=io.StringIO(""),
                               stdout=io.StringIO(), stderr=io.StringIO())
    assert code == 0
    assert [(e, p.get("source")) for e, p in seen] == [("model_changed", "resume"), ("stop", None)]


def test_main_runs_session_end_first_and_a_failing_stop_never_escapes(monkeypatch):
    from runtime import __main__ as rt_main, repl_state
    from ai_runtime_rex.core.guard import copyhooks
    for boom in (RuntimeError("mcp close failed"), KeyboardInterrupt()):
        order = []

        class _Loop:
            def stop(self):
                order.append("stop")
                raise boom

        monkeypatch.setattr(copyhooks, "session_end", lambda: order.append("session_end"))
        monkeypatch.setattr(rt_main, "_run", lambda args, env_only: 0)
        monkeypatch.setattr(rt_main, "_subcommand", lambda argv: None)
        monkeypatch.setattr(sys, "argv", ["ai-rex", "-i", "x"])
        repl_state._REPL_LOOP = _Loop()
        try:
            assert rt_main._main() == 0
        finally:
            repl_state._REPL_LOOP = None
        assert order == ["session_end", "stop"]


def test_a_user_message_that_mentions_the_mark_is_never_stripped():
    from ai_runtime_rex.core.agent.startctx import reinject
    loop = _loop()
    mine = ChatMessage(role="user", content=f"please explain {REINJECT_MARK} to me\n\n{REINJECT_MARK}\nfoo")
    out = reinject(loop, [mine, ChatMessage(role="assistant", content="ok")])
    out2 = reinject(loop, out)  # the real block is replaced, the user's text stays
    assert sum(m.content == mine.content for m in out2) == 1
    assert sum(str(m.content).startswith(REINJECT_MARK) for m in out2) == 1


def test_jsonl_bridge_publishes_stop_even_when_dispatch_raises():
    import queue
    from ai_runtime_rex.core.cli.jsonl_bridge import JsonlBridge
    engine = HookEngine()
    seen = _record(engine, HookEvent.STOP)
    loop = _loop(engine=engine)
    bridge = JsonlBridge.__new__(JsonlBridge)
    bridge.loop = loop
    bridge._ensure_loop = lambda: loop
    bridge.sessions = MagicMock()
    bridge.sessions.attach.return_value = []
    bridge.sessions.ready_fields.return_value = {}
    bridge.sessions.error = ""
    bridge.config = loop.config
    bridge.emit = lambda *a, **k: None
    bridge._reader = lambda: None
    bridge._queue = queue.Queue()
    bridge._queue.put({"type": "chat"})

    def boom(item):
        raise RuntimeError("dispatch bug")

    bridge._dispatch = boom
    try:
        bridge.run()
    except RuntimeError:
        pass
    assert [e for e, _ in seen] == ["stop"]
