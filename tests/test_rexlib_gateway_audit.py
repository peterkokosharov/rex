# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step G3: ``ModelPrices`` (the per-class price bound), ``CostMeter`` over the G2 cost records, audit events
and sinks, and the loop's cost limit reading the same price table (``RunOptions.prices``).

Every model is a ``FakeProvider``, time is a ``FakeClock``: no network, no waiting.
"""

from __future__ import annotations

import datetime
import json
import logging

import pytest

import rexlib
from rexlib import ChatMessage, ChatRequest, Limits, ProviderError, RunOptions, RunStatus, Usage
from rexlib.gateway import (AuditEvent, CostCapExceeded, CostMeter, Gateway, GatewayConfig, GatewayOptions,
                            JsonlAuditSink, LedgerError, LoggingAuditSink, ModelPrices, Price,
                            StorageAuditSink, TargetPrice, cost_usd)
from rexlib.storage import SqliteStorage, StorageError
from rexlib.testing import FakeClock, FakeProvider, reply

SECRET = "sk-ant-api03-SECRETSECRETSECRET"
PROMPT = "my private prompt text"
NOON = datetime.datetime(2026, 11, 30, 12, 0, tzinfo=datetime.UTC).timestamp()
MODELS = {
    "a": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}},
    "b": {"provider": "fake", "model": "upstream-b", "price": {"in": 1.0, "out": 20.0, "cache_read": 0.5}},
    "c": {"provider": "fake"},
}
CLASSES = {"large": ["a", "b"], "small": ["c", "b"]}
USAGE = Usage(input_tokens=1000, output_tokens=100)


def _config(classes=None):
    return GatewayConfig.from_dict({"models": MODELS, "classes": classes or CLASSES, "timezone": "UTC"})


def _gateway(scripts, config=None, clock=None, **options):
    config = config or _config()
    fakes = {mid: FakeProvider(scripts.get(mid, [])) for mid in config.models}
    clock = clock or FakeClock(NOON)
    return Gateway(config, GatewayOptions(providers=fakes, clock=clock, monotonic=clock, **options)), fakes


def _req(text=PROMPT):
    return ChatRequest([ChatMessage.user(text)])


# --- ModelPrices -------------------------------------------------------------------------------------------------

def test_model_prices_per_model_and_class_bound_field_by_field():
    prices = ModelPrices.from_config(_config())
    assert prices.price("a") == Price(3.0, 15.0, 0.3, 3.75)
    assert prices.price("large") == Price(3.0, 20.0, 0.5, 3.75)  # the highest member price of each field
    assert prices.price("upstream-b") == prices.price("b")  # the upstream name an answer may carry
    assert prices.price("c") is None and prices.price("small") is None  # an unpriced member: no bound
    assert prices.names() == ("a", "b", "c", "large", "small")
    assert "large" in prices and "upstream-b" in prices and "nope" not in prices
    assert prices.cost(USAGE, "large") == pytest.approx(cost_usd(Price(3.0, 20.0, 0.5, 3.75), USAGE))
    assert prices.for_target("large") == TargetPrice("large", Price(3.0, 20.0, 0.5, 3.75))


@pytest.mark.parametrize("name", ["c", "small", "nope", None])
def test_model_prices_refuse_unknown_or_unpriced_names(name):
    prices = ModelPrices.from_config(_config())
    with pytest.raises(ValueError):
        prices.cost(USAGE, name)
    if name is not None:
        with pytest.raises(ValueError):
            prices.for_target(name)


def test_model_prices_direct_construction_is_checked_and_read_only():
    prices = ModelPrices({"m": Price(1, 2, 0, 0)}, {"k": ["m"]})
    assert prices.price("k") == Price(1, 2, 0, 0)
    with pytest.raises(ValueError):
        ModelPrices({"m": Price(1, 2, 0, 0)}, {"k": ["missing"]})
    with pytest.raises(TypeError):
        ModelPrices({"m": 3.0})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        prices._models["m"] = None  # type: ignore[index]


def test_a_shared_upstream_name_is_priced_at_its_highest_entry():
    config = GatewayConfig.from_dict({"models": {
        "direct": {"provider": "fake", "model": "same", "price": {"in": 1.0, "out": 1.0}},
        "routed": {"provider": "fake", "model": "same", "price": {"in": 2.0, "out": 0.5}}},
        "classes": {"k": ["direct", "routed"]}})
    assert ModelPrices.from_config(config).price("same") == Price(2.0, 1.0, 0.2, 2.5)


# --- CostMeter ---------------------------------------------------------------------------------------------------

def test_cost_meter_charges_sums_and_checks_a_cap():
    clock = FakeClock(NOON)
    with SqliteStorage(clock=clock) as store:
        meter = CostMeter(store, clock=clock, timezone="UTC")
        entry = meter.charge("large", USAGE, Price(3.0, 15.0, 0.3, 3.75), model="a", target="large")
        assert entry["usd"] == pytest.approx(0.0045) and entry["priced"] and entry["ts"] == NOON
        assert entry["model"] == "a" and entry["input_tokens"] == 1000
        assert meter.charge("large", USAGE, None)["usd"] == 0.0  # unpriced: 0 USD, priced false
        meter.record({"scope": "user:ann", "usd": 0.25})
        assert meter.spent("large") == pytest.approx(0.0045) and meter.spent("user:ann") == 0.25
        assert meter.day() == (NOON - 12 * 3600, NOON + 12 * 3600)
        meter.check("user:ann", None)
        meter.check("user:ann", 0.5)
        with pytest.raises(CostCapExceeded) as info:
            meter.check("user:ann", 0.25)
        assert info.value.resets_at == NOON + 12 * 3600
        clock.advance(24 * 3600)  # a new day: nothing spent since local midnight
        assert meter.spent("user:ann") == 0.0 and meter.spent("user:ann", since=0.0) == 0.25


def test_gateway_charges_through_its_meter_and_prices():
    with SqliteStorage() as store:
        gateway, _ = _gateway({"a": [reply("x", usage=USAGE)]}, storage=store)
        assert isinstance(gateway.meter, CostMeter) and gateway.meter.storage is store
        assert gateway.prices.price("large") == Price(3.0, 20.0, 0.5, 3.75)
        gateway.complete("large", _req())
        assert gateway.spent_today("large") == pytest.approx(gateway.prices.cost(USAGE, "a"))


# --- audit events ------------------------------------------------------------------------------------------------

class _TimedProvider:
    """Advances the clock while it answers (so ``ms`` is measured) and fails or answers from a script."""

    def __init__(self, clock, script):
        self.clock, self.script = clock, list(script)

    def complete(self, request):
        self.clock.advance(0.25)
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def stream(self, request):
        raise NotImplementedError


def test_one_event_per_attempt_to_the_storage_by_default():
    clock = FakeClock(NOON)
    providers = {"a": _TimedProvider(clock, [ProviderError("busy", kind="rate_limit", status=429)]),
                 "b": _TimedProvider(clock, [reply("ok", usage=USAGE)]), "c": FakeProvider([])}
    with SqliteStorage(clock=clock) as store:
        gateway = Gateway(_config(), GatewayOptions(storage=store, providers=providers, clock=clock,
                                                    monotonic=clock, env={"K": SECRET}))
        gateway.complete("large", _req())
        events = store.query_audit(kind="gateway.call")
    first, second = events
    assert (first["model"], first["outcome"], first["error"], first["status"]) == ("a", "error", "rate_limit", 429)
    assert first["usd"] == 0.0 and first["ms"] == 250.0
    assert (second["model"], second["outcome"], second["error"]) == ("b", "ok", None)
    assert second["usd"] == pytest.approx(cost_usd(Price(1.0, 20.0, 0.5, 1.25), USAGE))
    assert (second["input_tokens"], second["output_tokens"]) == (1000, 100)
    assert second["target"] == "large" and second["class_name"] == "large" and second["provider"] == "fake"
    assert not second["streamed"] and not second["estimated"] and second["priced"]
    dumped = json.dumps(events)
    assert PROMPT not in dumped and SECRET not in dumped and '"ok"' in dumped


def test_estimated_unpriced_and_model_id_targets_are_recorded():
    with SqliteStorage() as store:
        gateway, _ = _gateway({"c": ["no usage"], "b": ["also none"]}, storage=store)
        gateway.complete("c", _req())
        gateway.complete("b", _req())
        c_event, b_event = store.query_audit(kind="gateway.call")
    assert c_event["estimated"] and not c_event["priced"] and c_event["usd"] == 0.0
    assert (b_event["target"], b_event["class_name"]) == ("b", "large")  # a model id: charged to the first class


def test_a_non_retryable_error_is_audited_and_raised():
    with SqliteStorage() as store:
        gateway, _ = _gateway({"a": [ProviderError("bad", kind="bad_request", status=400)]}, storage=store)
        with pytest.raises(ProviderError):
            gateway.complete("large", _req())
        (event,) = store.query_audit()
    assert (event["outcome"], event["error"], event["status"]) == ("error", "bad_request", 400)


def test_audit_extra_is_the_apps_opt_in_and_never_overrides_a_standard_field():
    def extra(request):
        return {"session": "s1", "user": "ann", "model": "forged", "prompt": request.messages[0].content}

    with SqliteStorage() as store:
        gateway, _ = _gateway({"a": ["x"]}, storage=store, audit_extra=extra)
        gateway.complete("large", _req())
        (event,) = store.query_audit(session="s1", user="ann")
    assert event["model"] == "a" and event["prompt"] == PROMPT  # the app chose to log the prompt


def test_a_failing_sink_never_fails_the_call():
    def broken(event):
        raise OSError(f"disk gone {SECRET}")

    notices: list[str] = []
    gateway, _ = _gateway({"a": ["x"]}, audit=broken, notice=notices.append)
    assert gateway.complete("large", _req()).choices[0]["message"]["content"] == "x"
    assert notices == ["audit event of 'a' lost: the audit sink failed (OSError)"]


def test_a_failing_sink_without_notice_logs_a_warning(caplog):
    def broken(event):
        raise ValueError("nope")

    gateway, _ = _gateway({"a": ["x"]}, audit=broken)
    with caplog.at_level(logging.WARNING, logger="rexlib.gateway.router"):
        gateway.complete("large", _req())
    assert "audit sink failed (ValueError)" in caplog.text


def test_no_storage_means_no_audit_unless_a_sink_is_given():
    seen: list[AuditEvent] = []
    gateway, _ = _gateway({"a": ["x", "y"]})
    gateway.complete("large", _req())  # nothing to write to, nothing fails
    gateway, _ = _gateway({"a": ["x"]}, audit=seen.append)
    gateway.complete("large", _req())
    assert [e.model for e in seen] == ["a"] and seen[0].kind == "gateway.call"


def test_a_ledger_failure_after_dispatch_is_audited_with_its_cost():
    class _NoRecord(SqliteStorage):
        def record_cost(self, entry):
            raise StorageError("disk full")

    with _NoRecord() as store:
        gateway, _ = _gateway({"a": [reply("paid", usage=USAGE)]}, storage=store)
        with pytest.raises(LedgerError):
            gateway.complete("large", _req())
        (event,) = store.query_audit()
    assert (event["outcome"], event["error"]) == ("ok", "storage") and event["usd"] == pytest.approx(0.0045)


def test_a_model_skipped_for_its_missing_key_leaves_no_event():
    data = {"models": {"k": {"provider": "openai-compatible", "base_url": "https://llm.example/v1",
                             "key_env": "K_KEY"}, "a": MODELS["a"]}, "classes": {"pair": ["k", "a"]}}
    seen: list[AuditEvent] = []
    gateway, _ = _gateway({"a": ["x"]}, config=GatewayConfig.from_dict(data), env={}, audit=seen.append)
    gateway.complete("pair", _req())
    assert [e.model for e in seen] == ["a"]


# --- sinks -------------------------------------------------------------------------------------------------------

def _event(**kw):
    fields = {"ts": NOON, "target": "large", "class_name": "large", "model": "a", "provider": "fake",
              "outcome": "ok", "ms": 1.5} | kw
    return AuditEvent(**fields)


def test_event_to_dict_is_flat_with_standard_fields_over_extra():
    record = _event(extra={"session": "s", "outcome": "forged"}).to_dict()
    assert record["outcome"] == "ok" and record["session"] == "s" and record["kind"] == "gateway.call"
    assert "extra" not in record


def test_jsonl_sink_appends_one_line_per_event(tmp_path):
    path = tmp_path / "audit.jsonl"
    sink = JsonlAuditSink(path)
    sink(_event())
    sink(_event(model="b", extra={"user": "ann"}))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["model"] for line in lines] == ["a", "b"] and json.loads(lines[1])["user"] == "ann"
    with pytest.raises(ValueError):
        sink(_event(extra={"bad": object()}))
    assert repr(sink).startswith("JsonlAuditSink(")


def test_logging_sink_writes_json_lines(caplog):
    with caplog.at_level(logging.INFO, logger="rexlib.audit"):
        LoggingAuditSink()(_event())
    assert json.loads(caplog.records[-1].getMessage())["model"] == "a"


def test_storage_sink_appends_to_the_storage():
    with SqliteStorage() as store:
        StorageAuditSink(store)(_event(extra={"session": "s9"}))
        assert store.query_audit(session="s9")[0]["ms"] == 1.5


# --- the loop's cost limit reads the same price table ---------------------------------------------------------------

def test_loop_cost_limit_uses_the_class_bound_from_the_gateway_prices():
    gateway, _ = _gateway({"a": [reply("one", usage=USAGE), reply("two", usage=USAGE)]})
    bound = gateway.prices.for_target("large")
    options = RunOptions(limits=Limits(cost_cap_usd=0.001), prices=bound)
    result = rexlib.run(gateway.provider("large"), [ChatMessage.user("hi")], options=options)
    assert result.status is RunStatus.COMPLETE
    assert result.cost_usd == pytest.approx(cost_usd(Price(3.0, 20.0, 0.5, 3.75), USAGE))  # the bound, not a's price
    assert result.cost_usd > gateway.spent_today("large")  # conservative: never below what the ledger charged


def test_loop_with_model_prices_prices_the_asked_name_first():
    prices = ModelPrices.from_config(_config())
    provider = FakeProvider([reply("x", usage=USAGE, model="dated-upstream-2026")])
    options = RunOptions(model="large", prices=prices)
    result = rexlib.run(provider, [ChatMessage.user("hi")], options=options)
    assert result.cost_usd == pytest.approx(prices.cost(USAGE, "large"))


def test_loop_cost_limit_stops_with_prices():
    provider = FakeProvider([reply(tool_calls=[{"id": "1", "type": "function",
                                                "function": {"name": "t", "arguments": "{}"}}], usage=USAGE)])
    options = RunOptions(limits=Limits(cost_cap_usd=0.001), prices=TargetPrice("x", Price(3.0, 15.0, 0, 0)))
    result = rexlib.run(provider, [ChatMessage.user("hi")], options=options)
    assert result.status is RunStatus.COST_LIMIT and result.turns == 1


def test_loop_refuses_cost_fn_and_prices_together():
    options = RunOptions(cost_fn=lambda usage, model: 0.0, prices=TargetPrice("x", Price(1, 1, 0, 0)))
    with pytest.raises(ValueError, match="not both"):
        rexlib.run(FakeProvider([]), [ChatMessage.user("hi")], options=options)
    with pytest.raises(ValueError, match="RunOptions.prices"):
        rexlib.run(FakeProvider([]), [ChatMessage.user("hi")], options=RunOptions(limits=Limits(cost_cap_usd=1.0)))


# --- review fixes ------------------------------------------------------------------------------------------------

def test_a_raising_notice_after_a_failing_sink_never_fails_the_call(caplog):
    def broken_sink(event):
        raise OSError("sink gone")

    def broken_notice(message):
        raise RuntimeError("notice gone")

    gateway, _ = _gateway({"a": ["x"]}, audit=broken_sink, notice=broken_notice)
    with caplog.at_level(logging.WARNING, logger="rexlib.gateway.router"):
        completion = gateway.complete("large", _req())
    assert completion.choices[0]["message"]["content"] == "x"
    assert "audit sink failed (OSError); notice failed too (RuntimeError)" in caplog.text


def test_a_cap_refusal_writes_one_refused_event():
    classes = {"large": {"models": ["a", "b"], "daily_cap_usd": 0.004}, "small": ["c", "b"]}
    with SqliteStorage() as store:
        gateway, fakes = _gateway({"a": [reply("x", usage=USAGE), "never"]}, config=_config(classes), storage=store)
        gateway.complete("large", _req())  # spends 0.0045 of 0.004
        with pytest.raises(CostCapExceeded):
            gateway.complete("large", _req())
        events = store.query_audit(kind="gateway.call")
    assert len(events) == 2 and len(fakes["a"].requests) == 1
    refused = events[1]
    assert (refused["outcome"], refused["error"], refused["class_name"]) == ("refused", "cost_cap", "large")
    assert refused["spent"] == pytest.approx(0.0045) and refused["cap"] == 0.004
    assert refused["model"] is None and refused["provider"] is None
    assert not {"usd", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"} & set(refused)
    assert "spent" not in events[0] and "cap" not in events[0]


def test_model_prices_without_run_options_model_fails_before_any_call():
    provider = FakeProvider([reply("x", usage=USAGE)])
    with pytest.raises(ValueError, match="for_target"):
        rexlib.run(provider, [ChatMessage.user("hi")], options=RunOptions(prices=ModelPrices.from_config(_config())))
    with pytest.raises(ValueError):  # an unpriced name fails up front too
        rexlib.run(provider, [ChatMessage.user("hi")],
                   options=RunOptions(model="small", prices=ModelPrices.from_config(_config())))
    assert provider.requests == []


def test_a_pricing_failure_after_a_call_is_an_error_result_with_the_history_kept():
    class _Flaky:
        def cost(self, usage, model):
            if usage.input_tokens:
                raise KeyError("price table lost")
            return 0.0

    call = {"id": "1", "type": "function", "function": {"name": "t", "arguments": "{}"}}
    provider = FakeProvider([reply("partial", tool_calls=[call], usage=USAGE)])
    result = rexlib.run(provider, [ChatMessage.user("hi")], options=RunOptions(prices=_Flaky()))
    assert result.status is RunStatus.ERROR and result.error is None and "KeyError" in result.reason
    assert result.messages[-1]["content"] == "partial" and "tool_calls" not in result.messages[-1]
    assert result.turns == 1 and result.usage.input_tokens == 1000
    broken = RunOptions(cost_fn=lambda usage, model: 1 / 0)
    result = rexlib.run(FakeProvider(["answer"]), [ChatMessage.user("hi")], options=broken)
    assert result.status is RunStatus.ERROR and "ZeroDivisionError" in result.reason


@pytest.mark.skipif(not hasattr(__import__("os"), "getuid"), reason="POSIX file modes only")
def test_jsonl_file_is_created_owner_only(tmp_path):
    path = tmp_path / "audit.jsonl"
    JsonlAuditSink(path)(_event())
    assert path.stat().st_mode & 0o777 == 0o600


def test_jsonl_one_write_per_event_and_the_path_resolved_once(tmp_path, monkeypatch):
    import os

    from rexlib.gateway import audit as audit_module

    monkeypatch.chdir(tmp_path)
    sink = JsonlAuditSink("audit.jsonl")
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")  # the path was resolved when the sink was made
    writes: list[bytes] = []
    real_write = os.write

    def counting_write(fd, data):
        writes.append(bytes(data))
        return real_write(fd, data)

    monkeypatch.setattr(audit_module.os, "write", counting_write)
    sink(_event())
    sink(_event(model="b"))
    assert len(writes) == 2 and all(w.endswith(b"\n") and w.count(b"\n") == 1 for w in writes)
    assert (tmp_path / "audit.jsonl").read_bytes() == b"".join(writes)


def test_json_lines_escape_unicode_line_breaks(tmp_path):
    path = tmp_path / "audit.jsonl"
    JsonlAuditSink(path)(_event(extra={"user": "a b c\u0085d"}))
    text = path.read_text(encoding="utf-8")
    assert " " not in text and " " not in text and "\u0085" not in text
    assert json.loads(text)["user"] == "a b c\u0085d"


def test_event_extra_is_deep_copied_and_frozen():
    extra = {"tags": ["x"]}
    event = _event(extra=extra)
    extra["tags"].append("changed")
    assert event.to_dict()["tags"] == ["x"]
    event.to_dict()["tags"].append("again")
    assert event.extra["tags"] == ["x"]
    with pytest.raises(TypeError):
        event.extra["new"] = 1  # type: ignore[index]


def test_a_model_id_that_is_also_an_alias_gets_the_highest_price():
    prices = ModelPrices({"gpt": Price(1, 1, 0, 0), "routed": Price(5, 0.5, 0, 0)}, {"k": ["gpt", "routed"]},
                         aliases={"gpt": ["routed"]})
    assert prices.price("gpt") == Price(5, 1, 0, 0)
