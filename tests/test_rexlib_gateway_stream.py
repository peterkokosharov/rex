# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step ST2: ``Gateway.stream`` (fallback only before the first chunk, ``StreamInterrupted`` after it, cap
before dispatch, cost and audit at the end, also for broken and abandoned streams).

Models are ``FakeProvider`` scripts (a list item is a stream given chunk by chunk, an exception in it is a
mid-stream failure) or the scripted 127.0.0.1 server; time is a ``FakeClock``: no network, no waiting.
"""

from __future__ import annotations

import datetime
import json

import pytest
from fakes.http_server import Answer, server  # noqa: F401 - server is a fixture

from rexlib import ChatCompletionChunk, ChatMessage, ChatRequest, ProviderError, StreamInterrupted, Usage
from rexlib.gateway import CostCapExceeded, Gateway, GatewayConfig, GatewayOptions, LedgerError
from rexlib.storage import SqliteStorage, StorageError
from rexlib.testing import FakeClock, FakeProvider, reply

NOON = datetime.datetime(2026, 11, 30, 12, 0, tzinfo=datetime.UTC).timestamp()
MODELS = {"a": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}},
          "b": {"provider": "fake", "price": {"in": 1.0, "out": 2.0}}}


def _gateway(scripts, *, cap=None, store=None, notices=None):
    classes = {"large": {"models": ["a", "b"], **({"daily_cap_usd": cap} if cap is not None else {})}}
    config = GatewayConfig.from_dict({"models": MODELS, "classes": classes, "timezone": "UTC"})
    fakes = {mid: FakeProvider(scripts.get(mid, [])) for mid in config.models}
    events = []
    clock = FakeClock(NOON)
    gateway = Gateway(config, GatewayOptions(providers=fakes, clock=clock, monotonic=clock, audit=events.append,
                                             storage=store, notice=(notices.append if notices is not None else None)))
    return gateway, fakes, events


def _req(text="hi"):
    return ChatRequest([ChatMessage.user(text)])


def _chunk(content=None, role=None, finish=None, usage=None, error=None):
    delta = {k: v for k, v in (("role", role), ("content", content)) if v is not None}
    return ChatCompletionChunk(id="c", model="m", usage=usage, error=error,
                               choices=[{"index": 0, "delta": delta, "finish_reason": finish}])


def _text(chunks):
    return "".join(c.content or "" for c in chunks)


def _err(kind, status=None):
    return ProviderError(f"{kind} failure", kind=kind, status=status)


# --- relaying, usage, estimate ----------------------------------------------------------------------------------

def test_a_stream_is_relayed_and_charged_from_its_final_usage():
    gateway, fakes, events = _gateway({"a": [reply("Hello world", usage=Usage(100, 10))]})
    chunks = list(gateway.stream("large", _req()))
    assert _text(chunks) == "Hello world" and chunks[-1].token_usage == Usage(100, 10)
    assert fakes["a"].requests[0].model == "a"
    (event,) = events
    assert (event.outcome, event.model, event.streamed, event.estimated) == ("ok", "a", True, False)
    assert (event.input_tokens, event.output_tokens) == (100, 10)
    assert event.usd == pytest.approx((100 * 3.0 + 10 * 15.0) / 1e6)
    assert gateway.spent_today("large") == pytest.approx(event.usd)


def test_a_stream_without_usage_is_estimated():
    gateway, _, events = _gateway({"a": [[_chunk("x" * 40), _chunk(finish="stop")]]})
    assert _text(gateway.stream("large", _req("y" * 400))) == "x" * 40
    (event,) = events
    assert event.estimated and event.input_tokens >= 100 and event.output_tokens >= 10 and event.usd > 0


# --- fallback before the first chunk, never after ---------------------------------------------------------------

def test_fallback_when_the_first_model_fails_before_any_output():
    role_only_then_fail = [_chunk(role="assistant", content=""), _err("server", 503)]
    gateway, fakes, events = _gateway({"a": [role_only_then_fail], "b": ["from b"]})
    chunks = list(gateway.stream("large", _req()))
    assert _text(chunks) == "from b" and all(c.delta.get("role") is None for c in chunks)  # a's head was held back
    assert [(e.model, e.outcome, e.error, e.streamed) for e in events] == [("a", "error", "server", True),
                                                                            ("b", "ok", None, True)]
    assert not gateway.healthy("a") and gateway.healthy("b")
    assert events[0].usd == 0.0 and gateway.spent_today("large") == pytest.approx(events[1].usd)


def test_fallback_when_opening_the_stream_raises():
    gateway, fakes, events = _gateway({"a": [_err("rate_limit", 429)], "b": ["ok"]})
    assert _text(gateway.stream("large", _req())) == "ok"
    assert [e.outcome for e in events] == ["error", "ok"]


def test_no_fallback_on_a_non_retryable_error_before_output():
    gateway, fakes, events = _gateway({"a": [_err("bad_request", 400)], "b": ["never"]})
    with pytest.raises(ProviderError) as info:
        list(gateway.stream("large", _req()))
    assert info.value.kind == "bad_request" and fakes["b"].requests == [] and gateway.healthy("a")


def test_a_failure_after_the_first_chunk_ends_the_stream_with_the_partial_text():
    lost = _err("network")
    gateway, fakes, events = _gateway({"a": [[_chunk("Hel"), _chunk("lo"), lost]], "b": ["never"]})
    seen = []
    with pytest.raises(StreamInterrupted) as info:
        for chunk in gateway.stream("large", _req()):
            seen.append(chunk.content)
    error = info.value
    assert seen == ["Hel", "lo"] and error.partial == "Hello" and error.model == "a"
    assert isinstance(error, ProviderError) and error.kind == "network" and error.__cause__ is lost
    assert fakes["b"].requests == [] and not gateway.healthy("a")  # no switch mid-answer; a cools down
    (event,) = events
    assert (event.outcome, event.error, event.streamed, event.estimated) == ("error", "network", True, True)
    assert event.usd > 0 and gateway.spent_today("large") == pytest.approx(event.usd)


def test_an_error_chunk_after_output_is_a_stream_interruption():
    gateway, _, events = _gateway({"a": [[_chunk("par"), _chunk(error={"message": "upstream died"})]]})
    with pytest.raises(StreamInterrupted) as info:
        list(gateway.stream("large", _req()))
    assert info.value.kind == "bad_response" and info.value.partial == "par" and gateway.healthy("a")


def test_every_model_failing_before_output_names_each():
    gateway, _, events = _gateway({"a": [_err("server", 500)], "b": [[_err("timeout")]]})
    with pytest.raises(ProviderError, match=r"a \(server\), b \(timeout\)") as info:
        list(gateway.stream("large", _req()))
    assert not isinstance(info.value, StreamInterrupted) and len(events) == 2


# --- cap, abandoned streams, interrupts, ledger -----------------------------------------------------------------

def test_the_cap_is_checked_before_dispatch():
    gateway, fakes, events = _gateway({"a": [reply("x", usage=Usage(1_000_000, 0))]}, cap=1.0)
    list(gateway.stream("large", _req()))  # 3 USD: over the cap afterwards (soft cap)
    with pytest.raises(CostCapExceeded):
        gateway.stream("large", _req())  # refused at the call, before any next()
    assert len(fakes["a"].requests) == 1 and events[-1].outcome == "refused"


def test_an_abandoned_stream_is_charged_and_audited_and_closes_upstream():
    gateway, fakes, events = _gateway({"a": [reply("abcdefghijkl", usage=Usage(5, 5))]})
    stream = gateway.stream("large", _req())
    assert next(stream).content == "abcd"
    stream.close()
    assert fakes["a"].abandoned == 1
    (event,) = events
    assert (event.outcome, event.streamed, event.estimated) == ("abandoned", True, True)
    assert event.usd > 0 and gateway.spent_today("large") == pytest.approx(event.usd)


def test_keyboard_interrupt_while_streaming_is_charged_and_propagates():
    gateway, fakes, events = _gateway({"a": [[_chunk("Hi"), KeyboardInterrupt()]], "b": ["never"]})
    with pytest.raises(KeyboardInterrupt):
        list(gateway.stream("large", _req()))
    assert [e.outcome for e in events] == ["abandoned"] and fakes["b"].requests == []
    assert gateway.spent_today("large") > 0


def test_keyboard_interrupt_before_the_first_chunk_does_not_fall_back():
    gateway, fakes, events = _gateway({"a": [[KeyboardInterrupt()]], "b": ["never"]})
    with pytest.raises(KeyboardInterrupt):
        list(gateway.stream("large", _req()))
    assert [e.outcome for e in events] == ["abandoned"] and fakes["b"].requests == []


class _BrokenLedger(SqliteStorage):
    def record_cost(self, entry):
        raise StorageError("disk full")


def test_a_ledger_failure_fails_a_complete_stream_but_never_hides_a_broken_one():
    store, notices = _BrokenLedger(), []
    gateway, _, events = _gateway({"a": [reply("done", usage=Usage(1, 1)), [_chunk("p"), _err("server", 502)]]},
                                  store=store, notices=notices)
    with pytest.raises(LedgerError) as info:
        list(gateway.stream("large", _req()))
    assert isinstance(info.value.__cause__, StorageError) and events[-1].error == "storage"
    with pytest.raises(StreamInterrupted):
        list(gateway.stream("large", _req()))
    assert any("cost of the error stream" in n for n in notices)
    store.close()


# --- through the gateway's own HTTP providers ---------------------------------------------------------------------

def _sse(*deltas, done=True):
    lines = []
    for delta in deltas:
        lines += ["data: " + json.dumps({"choices": [{"index": 0, **delta}]}), ""]
    return lines + (["data: [DONE]", ""] if done else [])


def test_http_fallback_before_output_and_interruption_after_it(server):
    models = {"m1": {"provider": "openai-compatible", "base_url": server.url, "price": {"in": 1.0, "out": 1.0}},
              "m2": {"provider": "openai-compatible", "base_url": server.url, "price": {"in": 1.0, "out": 1.0}}}
    config = GatewayConfig.from_dict({"models": models, "classes": {"c": ["m1", "m2"]}, "timezone": "UTC"})
    events = []
    gateway = Gateway(config, GatewayOptions(clock=FakeClock(NOON), audit=events.append))
    usage = {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
    server.answers += [Answer(status=500, body=b'{"error": "boom"}'),
                       Answer(lines=_sse({"delta": {"content": "Hi"}}, {"delta": {}, "finish_reason": "stop"},
                                         done=False) + ["data: " + json.dumps(usage), "", "data: [DONE]", ""])]
    assert _text(gateway.stream("c", _req())) == "Hi"
    assert [(e.model, e.outcome, e.input_tokens, e.estimated) for e in events] == [("m1", "error", 0, False),
                                                                                  ("m2", "ok", 7, False)]
    server.answers.append(Answer(lines=_sse({"delta": {"content": "Hal"}}, done=False)))  # m1 cools: m2 serves
    with pytest.raises(StreamInterrupted) as info:
        list(gateway.stream("c", _req()))
    assert info.value.partial == "Hal" and info.value.kind == "network" and info.value.model == "m2"
    assert events[-1].outcome == "error" and events[-1].estimated


# --- review fixes (Opus review of ST1-ST3) --------------------------------------------------------------------------

class _Odd:
    """A chunk a provider should never yield: reading its delta raises."""

    error = None

    @property
    def delta(self):
        raise TypeError("delta is a list")


def test_an_unreadable_chunk_is_an_error_with_fallback_before_output():
    gateway, fakes, events = _gateway({"a": [[_Odd()]], "b": ["from b"]})
    with pytest.raises(ProviderError) as info:  # bad_response is not retryable: it surfaces, audited as error
        list(gateway.stream("large", _req()))
    assert info.value.kind == "bad_response" and [e.outcome for e in events] == ["error"]


def test_an_unreadable_chunk_after_output_is_a_stream_interruption_not_abandoned():
    gateway, _, events = _gateway({"a": [[_chunk("par"), _Odd()]]})
    with pytest.raises(StreamInterrupted) as info:
        list(gateway.stream("large", _req()))
    assert info.value.kind == "bad_response" and [e.outcome for e in events] == ["error"]


def test_stream_interrupted_carries_what_was_charged():
    gateway, _, events = _gateway({"a": [[_chunk("x" * 40), _err("network")]]})
    with pytest.raises(StreamInterrupted) as info:
        list(gateway.stream("large", _req()))
    (event,) = events
    assert info.value.estimated and info.value.usage == Usage(event.input_tokens, event.output_tokens)
    assert info.value.usage.output_tokens >= 10


def test_the_cap_and_the_order_are_checked_again_on_the_first_next():
    gateway, fakes, events = _gateway({"a": [reply("x", usage=Usage(1_000_000, 0))], "b": ["y"]}, cap=1.0)
    kept = gateway.stream("large", _req())  # checked now: nothing spent yet
    list(gateway.stream("large", _req()))   # another call spends 3 USD meanwhile
    with pytest.raises(CostCapExceeded):
        next(kept)
    assert fakes["b"].requests == [] and events[-1].outcome == "refused"
    gateway2, fakes2, _ = _gateway({"a": ["late a"], "b": ["b serves"]})
    kept2 = gateway2.stream("large", _req())
    gateway2._cool_down("a", _err("server", 500))  # a starts cooling after stream() but before next()
    assert _text(kept2) == "b serves" and fakes2["a"].requests == []


def test_an_interrupt_before_any_chunk_is_charged_zero():
    gateway, _, events = _gateway({"a": [[KeyboardInterrupt()]]})
    with pytest.raises(KeyboardInterrupt):
        list(gateway.stream("large", _req("y" * 400)))
    (event,) = events
    assert (event.outcome, event.estimated, event.input_tokens, event.usd) == ("abandoned", False, 0, 0.0)


def test_stopping_at_the_finish_reason_without_draining_is_abandoned():
    gateway, _, events = _gateway({"a": [[_chunk("done"), _chunk(finish="stop"), _chunk(usage={
        "prompt_tokens": 5, "completion_tokens": 1})]]})
    for chunk in gateway.stream("large", _req()):
        if chunk.finish_reason:
            break
    assert [e.outcome for e in events] == ["abandoned"]


def test_gateway_stream_deadline_reaches_the_providers_it_builds(server):
    models = {"m": {"provider": "openai-compatible", "base_url": server.url}}
    config = GatewayConfig.from_dict({"models": models, "classes": {"c": ["m"]}})
    gateway = Gateway(config, GatewayOptions(stream_deadline=12.5))
    assert gateway._providers["m"].stream_deadline == 12.5
