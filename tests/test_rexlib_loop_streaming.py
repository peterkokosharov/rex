# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step ST3: ``loop.run(..., options=RunOptions(stream=True))`` through a ``Gateway``: ``on_token``, the cost
limit and the audit as without streaming; Ctrl-C closes the HTTP response; the streaming demo runs.

``FakeProvider`` models and the scripted 127.0.0.1 server only: no network.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fakes.http_server import Answer, RecordingHttp, server  # noqa: F401 - server is a fixture

from rexlib import (ChatCompletionChunk, ChatMessage, Limits, LoopHooks, ProviderError, RunOptions, RunStatus,
                    StreamInterrupted, Usage, function_tool, run)
from rexlib.gateway import Gateway, GatewayConfig, GatewayOptions
from rexlib.testing import FakeClock, FakeProvider, reply, tool_call

ROOT = Path(__file__).resolve().parent.parent
NOON = datetime.datetime(2026, 11, 30, 12, 0, tzinfo=datetime.UTC).timestamp()
MODELS = {"a": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}},
          "b": {"provider": "fake", "price": {"in": 1.0, "out": 2.0}}}


@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


def _gateway(scripts):
    config = GatewayConfig.from_dict({"models": MODELS, "classes": {"large": ["a", "b"]}, "timezone": "UTC"})
    fakes = {mid: FakeProvider(scripts.get(mid, [])) for mid in config.models}
    events = []
    clock = FakeClock(NOON)
    gateway = Gateway(config, GatewayOptions(providers=fakes, clock=clock, monotonic=clock, audit=events.append))
    return gateway, fakes, events


def _stream_options(gateway, **limits):
    return RunOptions(stream=True, prices=gateway.prices.for_target("large"), limits=Limits(**limits))


def test_run_streams_through_the_gateway_with_fallback_and_on_token():
    gateway, fakes, events = _gateway({"a": [ProviderError("overloaded", kind="server", status=529)],
                                       "b": [reply("streamed answer", usage=Usage(20, 4))]})
    tokens = []
    result = run(gateway.provider("large"), [ChatMessage.user("hi")], hooks=LoopHooks(on_token=tokens.append),
                 options=_stream_options(gateway))
    assert result.status == RunStatus.COMPLETE and result.text == "streamed answer"
    assert "".join(tokens) == "streamed answer" and len(tokens) > 1  # token by token, only from b
    assert result.usage == Usage(20, 4) and not result.estimated
    assert result.cost_usd == pytest.approx((20 * 3.0 + 4 * 15.0) / 1e6)  # the class bound (highest price)
    assert [(e.model, e.outcome, e.streamed) for e in events] == [("a", "error", True), ("b", "ok", True)]
    assert gateway.spent_today("large") == pytest.approx((20 * 1.0 + 4 * 2.0) / 1e6)  # what b really cost


def test_tool_turns_and_the_cost_limit_work_as_without_streaming():
    expensive = Usage(1_000_000, 0)  # 3 USD at the class bound
    results = []
    for stream in (True, False):
        gateway, fakes, events = _gateway({"a": [reply(tool_calls=[tool_call("add", a=1, b=2)], usage=expensive),
                                                 reply("3", usage=expensive)]})
        options = _stream_options(gateway, cost_cap_usd=1.0)
        result = run(gateway.provider("large"), [ChatMessage.user("1+2?")], [add],
                     options=RunOptions(stream=stream, prices=options.prices, limits=options.limits))
        assert result.status == RunStatus.COST_LIMIT and result.turns == 1
        assert result.messages[-1] == {"role": "tool", "tool_call_id": "call_add", "content": "3"}
        assert [(e.outcome, e.streamed) for e in events] == [("ok", stream)]
        results.append((result.status, result.cost_usd, result.usage, result.messages))
    assert results[0] == results[1]  # streaming changes nothing but how the answer arrives


def test_a_broken_stream_ends_the_run_with_the_partial_text_in_the_error():
    partial = ChatCompletionChunk(choices=[{"index": 0, "delta": {"content": "Once upon"}}])
    gateway, fakes, events = _gateway({"a": [[partial, ProviderError("reset", kind="network")]], "b": ["never"]})
    tokens = []
    result = run(gateway.provider("large"), [ChatMessage.user("story")], hooks=LoopHooks(on_token=tokens.append),
                 options=_stream_options(gateway))
    assert result.status == RunStatus.ERROR and isinstance(result.error, StreamInterrupted)
    assert result.error.partial == "Once upon" == "".join(tokens) and fakes["b"].requests == []
    assert [(e.outcome, e.estimated) for e in events] == [("error", True)]
    (event,) = events  # the run counts what the gateway charged for the broken attempt
    assert result.usage == Usage(event.input_tokens, event.output_tokens) == result.error.usage
    assert result.estimated and result.cost_usd == pytest.approx((event.input_tokens * 3.0
                                                                  + event.output_tokens * 15.0) / 1e6)


def _http_gateway(server, backend):
    models = {"m": {"provider": "openai-compatible", "base_url": server.url, "price": {"in": 1.0, "out": 1.0}}}
    config = GatewayConfig.from_dict({"models": models, "classes": {"c": ["m"]}, "timezone": "UTC"})
    events = []
    return Gateway(config, GatewayOptions(clock=FakeClock(NOON), audit=events.append, http_backend=backend)), events


def _sse_text(*pieces):
    lines = []
    for piece in pieces:
        if isinstance(piece, float):
            lines.append(piece)
            continue
        lines += ["data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": piece}}]}), ""]
    return lines


def test_ctrl_c_in_on_token_closes_the_http_response_and_is_charged(server):
    server.answers.append(Answer(lines=_sse_text("first", 0.5, "second") + ["data: [DONE]", ""]))
    backend = RecordingHttp()
    gateway, events = _http_gateway(server, backend)

    def interrupt(text):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(gateway.provider("c"), [ChatMessage.user("hi")], hooks=LoopHooks(on_token=interrupt),
            options=RunOptions(stream=True))
    assert backend.responses[0].closed
    assert [(e.outcome, e.streamed, e.estimated) for e in events] == [("abandoned", True, True)]
    assert gateway.spent_today("c") > 0


def test_ctrl_c_while_reading_closes_the_http_response(server):
    server.answers.append(Answer(lines=_sse_text("first", "second", "third") + ["data: [DONE]", ""]))
    backend = RecordingHttp(interrupt_after=4)  # Ctrl-C while reading "third"
    gateway, events = _http_gateway(server, backend)
    tokens = []
    with pytest.raises(KeyboardInterrupt):
        run(gateway.provider("c"), [ChatMessage.user("hi")], hooks=LoopHooks(on_token=tokens.append),
            options=RunOptions(stream=True))
    assert tokens == ["first", "second"] and backend.responses[0].closed
    assert [e.outcome for e in events] == ["abandoned"]


def test_the_streaming_demo_runs_offline():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "rexlib")}
    out = subprocess.run([sys.executable, str(ROOT / "rexlib" / "demos" / "gateway_streaming.py")], env=env,
                         capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, cwd=ROOT / "rexlib")
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.startswith("Tokens arrive one piece at a time.\ncomplete; charged 0.000018 USD")
    assert "big: error, streamed=True" in out.stdout and "backup: ok, streamed=True" in out.stdout
