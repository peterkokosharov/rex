# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Characterisation of the JSONL bridge's model switch (TUI plan E4, written before the change): the wire output
of ``{"type":"model"}`` for an empty name, a loop without ``report_context``, a ``report_context`` that does not
call ``on_context``, one that fails, and a real ``AgentLoop``. E4 moves the body into one engine function; this
output must not change."""
import io
import json
from types import SimpleNamespace

from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.cli.jsonl_bridge import JsonlBridge
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.runtime.embed import GatewayLLM


class _Loop:
    def __init__(self, report=None):
        self.llm = SimpleNamespace(default_model="a")
        if report is not None:
            self.report_context = report

    def interrupt(self):
        pass


def _run(lines, factory, model="a"):
    cfg = Config({"liteLLM": {"model": model, "base_url": "http://x", "api_key": "k"}})
    out = io.StringIO()
    bridge = JsonlBridge(cfg, loop_factory=factory, stream=io.StringIO("".join(l + "\n" for l in lines)), out=out)
    bridge.run()
    return [json.loads(x) for x in out.getvalue().splitlines()], cfg, bridge


def test_empty_name_is_an_error_and_changes_nothing():
    events, cfg, _ = _run(['{"type":"model","model":""}', '{"type":"bye"}'], lambda b: _Loop())
    assert events == [{"type": "ready", "model": "a"}, {"type": "error", "message": "empty model name"},
                      {"type": "bye"}]
    assert cfg.get("liteLLM.model") == "a"


def test_loop_without_report_context_gives_model_ok_only():
    events, cfg, bridge = _run(['{"type":"model","model":"b"}', '{"type":"bye"}'], lambda b: _Loop())
    assert events == [{"type": "ready", "model": "a"}, {"type": "model_ok", "model": "b"}, {"type": "bye"}]
    assert cfg.get("liteLLM.model") == "b" and bridge.loop.llm.default_model == "b"


def test_report_context_return_value_is_used_when_on_context_is_not_called():
    status = {"used": 1, "limit": 10, "percent": 10, "model": "b", "source": "config"}
    events, _, _ = _run(['{"type":"model","model":"b"}', '{"type":"bye"}'], lambda b: _Loop(lambda: status))
    assert events[1:3] == [{"type": "model_ok", "model": "b"}, {"type": "context", **status}]


def test_failing_report_context_gives_an_error_after_model_ok():
    def boom():
        raise RuntimeError("no table")
    events, cfg, _ = _run(['{"type":"model","model":"b"}', '{"type":"bye"}'], lambda b: _Loop(boom))
    assert events == [{"type": "ready", "model": "a"}, {"type": "model_ok", "model": "b"},
                      {"type": "error", "message": "context estimate failed: no table"}, {"type": "bye"}]
    assert cfg.get("liteLLM.model") == "b"


def test_real_loop_switch_and_context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def factory(bridge):
        return create_agent_loop(bridge.config, llm_client=GatewayLLM(lambda body: iter(()), "a",
                                                                      context_window=None),
                                 tool_names=[], on_context=bridge.on_context, install_signal_handler=False)
    events, cfg, bridge = _run(['{"type":"model","model":"claude-sonnet-4-0"}', '{"type":"bye"}'], factory)
    assert [e["type"] for e in events] == ["ready", "model_ok", "context", "bye"]
    ctx = events[2]
    assert ctx["model"] == "claude-sonnet-4-0" and ctx["limit"] == 200000 and set(ctx) == {
        "type", "used", "limit", "percent", "model", "source"}
    assert bridge.loop.llm.default_model == "claude-sonnet-4-0" and cfg.get("liteLLM.model") == "claude-sonnet-4-0"
