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
        injected = [m for m in loop.state.messages if str(m.content).startswith(REINJECT_MARK)]
        assert len(injected) == 1  # replaced, never piled up
        assert injected[0].content == f"{REINJECT_MARK}\n{at_start}"
        assert RULE in injected[0].content
    assert loop.state.messages[-1].content == "the last question"


def test_manual_compact_also_reinjects():
    loop = _loop(window=3000)
    _fill(loop)
    assert loop.compact_now()
    assert build_start_context(loop) in loop.state.messages[0].content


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
