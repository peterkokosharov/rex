# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib step G2: ``Gateway`` routing, fallback, cooldown, keys read at call time, cost records and daily caps.

Every model is a ``FakeProvider`` (or the scripted 127.0.0.1 server for the providers the gateway builds itself),
time is a ``FakeClock``: no network, no waiting.
"""

from __future__ import annotations

import datetime
import zoneinfo

import pytest
from fakes.http_server import Answer, server  # noqa: F401 - server is a fixture

import rexlib
from rexlib import ChatMessage, ChatRequest, Provider, ProviderError, Usage
from rexlib.gateway import (ConfigError, CostCapExceeded, Gateway, GatewayConfig, GatewayOptions, Price, cost_usd,
                            day_bounds)
from rexlib.gateway import LedgerError
from rexlib.providers.errors import http_error
from rexlib.storage import SqliteStorage, StorageError
from rexlib.testing import FakeClock, FakeProvider, reply

SECRET = "sk-ant-api03-SECRETSECRETSECRET"
NOON = datetime.datetime(2026, 11, 30, 12, 0, tzinfo=datetime.UTC).timestamp()
MODELS = {
    "a": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}, "max_output": 100},
    "b": {"provider": "fake", "model": "upstream-b", "price": {"in": 1.0, "out": 2.0}},
    "c": {"provider": "fake"},
}
CLASSES = {"large": ["a", "b"], "small": ["c", "b"]}


def _config(models=None, classes=None, **top):
    return GatewayConfig.from_dict({"models": models or MODELS, "classes": classes or CLASSES, "timezone": "UTC",
                                    **top})


def _gateway(scripts, config=None, clock=None, **options):
    fakes = {mid: FakeProvider(script) for mid, script in scripts.items()}
    config = config or _config()
    fakes |= {mid: FakeProvider([]) for mid in config.models if mid not in fakes}
    clock = clock or FakeClock(NOON)  # one fake clock serves as wall clock and as monotonic clock here
    gateway = Gateway(config, GatewayOptions(providers=fakes, clock=clock, monotonic=clock, **options))
    return gateway, fakes


def _req(text="hi", **kw):
    return ChatRequest([ChatMessage.user(text)], **kw)


def _err(kind, status=None, retry_after=None):
    return ProviderError(f"{kind} failure", kind=kind, status=status, retry_after=retry_after)


def _text(completion):
    return completion.choices[0]["message"]["content"]


# --- routing ---------------------------------------------------------------------------------------------------

def test_primary_serves_with_its_upstream_name_and_max_output_clamp():
    gateway, fakes = _gateway({"a": ["from a", "again"], "b": ["from b"]})
    assert _text(gateway.complete("large", _req(max_tokens=500))) == "from a"
    assert _text(gateway.complete("b", _req(max_tokens=500))) == "from b"
    sent_a, sent_b = fakes["a"].requests[0], fakes["b"].requests[0]
    assert (sent_a.model, sent_a.max_tokens) == ("a", 100)  # clamped to max_output
    assert (sent_b.model, sent_b.max_tokens) == ("upstream-b", 500)  # no max_output: unchanged
    gateway.complete("large", _req())
    assert fakes["a"].requests[1].max_tokens == 100  # none asked: max_output


@pytest.mark.parametrize("error", [_err("rate_limit", 429), _err("server", 529), _err("server", 503),
                                   _err("timeout", 408), _err("timeout"), _err("network")])
def test_fallback_on_retryable_errors_cools_the_model_down(error):
    clock = FakeClock(NOON)
    gateway, fakes = _gateway({"a": [error, "a again"], "b": ["b1", "b2"]}, clock=clock)
    assert _text(gateway.complete("large", _req())) == "b1"
    assert not gateway.healthy("a") and gateway.healthy("b")
    clock.advance(29)
    assert _text(gateway.complete("large", _req())) == "b2"  # a still cooling (30 s)
    clock.advance(1)
    assert gateway.healthy("a") and _text(gateway.complete("large", _req())) == "a again"
    assert len(fakes["a"].requests) == 2 and len(fakes["b"].requests) == 2


def test_retry_after_longer_than_the_cooldown_wins():
    clock = FakeClock(NOON)
    gateway, _ = _gateway({"a": [_err("rate_limit", 429, retry_after=120.0)], "b": ["b"]}, clock=clock)
    gateway.complete("large", _req())
    clock.advance(119)
    assert not gateway.healthy("a")
    clock.advance(1)
    assert gateway.healthy("a")


def test_configured_cooldown_is_used():
    clock = FakeClock(NOON)
    gateway, _ = _gateway({"a": [_err("server", 500)], "b": ["b"]}, config=_config(cooldown=5), clock=clock)
    gateway.complete("large", _req())
    clock.advance(5)
    assert gateway.healthy("a")


def test_when_every_model_is_cooling_all_are_tried_in_order():
    gateway, fakes = _gateway({"a": [_err("server", 500), "a back"], "b": [_err("server", 502)]})
    with pytest.raises(ProviderError) as info:
        gateway.complete("large", _req())
    assert info.value.kind == "server" and info.value.status == 502
    assert "a (server)" in str(info.value) and "b (server)" in str(info.value)
    assert isinstance(info.value.__cause__, ProviderError)
    assert _text(gateway.complete("large", _req())) == "a back"  # both cooling: tried in order anyway


@pytest.mark.parametrize("error", [_err("bad_request", 400), _err("auth", 401), _err("auth", 403), _err("tls"),
                                   _err("bad_response")])
def test_no_fallback_on_request_key_or_answer_errors(error):
    gateway, fakes = _gateway({"a": [error], "b": ["never"]})
    with pytest.raises(ProviderError) as info:
        gateway.complete("large", _req())
    assert info.value is error and fakes["b"].requests == []
    assert gateway.healthy("a")  # not cooled down: a configuration error must surface, not be skipped


def test_other_exceptions_propagate_unchanged():
    gateway, _ = _gateway({"a": [KeyError("bug")], "b": ["never"]})
    with pytest.raises(KeyError):
        gateway.complete("large", _req())


def test_each_model_is_tried_at_most_once_per_call():
    gateway, fakes = _gateway({"a": [_err("server", 500)], "b": [_err("network")]})
    with pytest.raises(ProviderError, match="every model of 'large' failed"):
        gateway.complete("large", _req())
    assert len(fakes["a"].requests) == 1 and len(fakes["b"].requests) == 1


def test_a_model_id_target_uses_that_model_alone():
    gateway, fakes = _gateway({"b": [_err("server", 500)]})
    with pytest.raises(ProviderError):
        gateway.complete("b", _req())
    assert fakes["a"].requests == [] and fakes["c"].requests == []


def test_unknown_targets_and_names_are_value_errors():
    gateway, _ = _gateway({})
    for call in (lambda: gateway.complete("huge", _req()), lambda: gateway.provider("huge"),
                 lambda: gateway.healthy("large"), lambda: gateway.spent_today("a")):
        with pytest.raises(ValueError):
            call()
    assert gateway.targets() == ("large", "small", "a", "b", "c")


# --- keys ------------------------------------------------------------------------------------------------------

KEYED = {"k1": {"provider": "fake", "price": {"in": 1, "out": 1}}, "k2": {"provider": "fake"}}


def _keyed_config():
    config = _config(KEYED, {"pair": ["k1", "k2"]})
    # fake entries take no key_env from a dict; give them one through the dataclass (as an app's factory would)
    models = {mid: _with_key(m, f"{mid.upper()}_KEY") for mid, m in config.models.items()}
    return GatewayConfig(models, config.classes, "UTC")


def _with_key(model, name):
    from rexlib.gateway import ModelConfig
    return ModelConfig(model.id, "openai-compatible", model.model, "https://llm.example/v1", name,
                       price=model.price)


def test_a_model_without_its_key_is_skipped_and_the_key_is_read_at_call_time():
    env: dict[str, str] = {"K2_KEY": "x"}
    notices: list[str] = []
    gateway, fakes = _gateway({"k1": ["one"], "k2": ["two"]}, config=_keyed_config(), env=env,
                              notice=notices.append)
    assert notices == ["model 'k1' is skipped while the environment variable K1_KEY is not set"]
    assert not gateway.healthy("k1") and gateway.healthy("k2")
    assert _text(gateway.complete("pair", _req())) == "two"
    env["K1_KEY"] = SECRET  # set later: the next call sees it (no restart)
    assert _text(gateway.complete("pair", _req())) == "one"
    assert gateway.healthy("k1")


def test_no_model_with_its_key_names_the_variables_never_a_value():
    env = {"K1_KEY": "  ", "OTHER": SECRET}  # blank counts as missing
    gateway, _ = _gateway({}, config=_keyed_config(), env=env)
    with pytest.raises(ProviderError) as info:
        gateway.complete("pair", _req())
    message = str(info.value)
    assert info.value.kind == "auth" and not info.value.retryable
    assert "K1_KEY not set" in message and "K2_KEY not set" in message and "SECRET" not in message


def test_built_provider_reads_the_key_at_call_time_and_never_shows_it(server, monkeypatch):
    completion = {"id": "x", "model": "m", "created": 0, "object": "chat.completion",
                  "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
                  "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    config = GatewayConfig.from_dict({"models": {"m": {"provider": "openai-compatible", "base_url": server.url,
                                                       "key_env": "REXLIB_G2_TEST_KEY"}},
                                      "classes": {"only": ["m"]}})
    monkeypatch.setenv("REXLIB_G2_TEST_KEY", "first-key")
    gateway = Gateway(config, GatewayOptions(clock=FakeClock(NOON)))  # env=None: the process environment
    server.answers += [Answer(body=completion), Answer(status=401, body=f"bad key {SECRET}".encode())]
    assert _text(gateway.complete("only", _req())) == "ok"
    monkeypatch.setenv("REXLIB_G2_TEST_KEY", SECRET)  # rotated: used by the next call
    with pytest.raises(ProviderError) as info:
        gateway.complete("only", _req())
    auth = [r["headers"]["authorization"] for r in server.requests]
    assert auth == ["Bearer first-key", f"Bearer {SECRET}"]
    assert SECRET not in str(info.value) and SECRET not in repr(gateway) and SECRET not in repr(info.value)
    monkeypatch.delenv("REXLIB_G2_TEST_KEY")
    assert not gateway.healthy("m")
    gateway.close()


# --- costs and caps --------------------------------------------------------------------------------------------

def test_cost_math_uses_price_per_million_tokens():
    price = Price(3.0, 15.0, 0.3, 3.75)
    usage = Usage(input_tokens=1_000_000, output_tokens=200_000, cache_read_tokens=500_000,
                  cache_write_tokens=100_000)
    assert cost_usd(price, usage) == pytest.approx(3.0 + 3.0 + 0.15 + 0.375)


def test_a_successful_call_records_its_cost_under_the_class():
    store = SqliteStorage()
    usage = Usage(input_tokens=1000, output_tokens=100, cache_read_tokens=2000, cache_write_tokens=0)
    gateway, _ = _gateway({"a": [reply("x", usage=usage)], "b": [reply("y")]}, storage=store)
    gateway.complete("large", _req())
    expected_a = (1000 * 3.0 + 100 * 15.0 + 2000 * 0.3) / 1e6
    assert gateway.spent_today("large") == pytest.approx(expected_a)
    gateway.complete("b", _req())  # a model id is charged to the first class listing it ("large")
    assert gateway.spent_today("large") > expected_a  # b's estimated usage costs something too
    assert gateway.spent_today("small") == 0.0
    assert store.spent("large", NOON - 1) == pytest.approx(gateway.spent_today("large"))
    gateway.close()
    assert store.spent("large", 0) > 0  # a storage passed in stays open
    store.close()


def test_cost_records_carry_tokens_and_flags(monkeypatch):
    recorded: list[dict] = []
    store = SqliteStorage()
    monkeypatch.setattr(store, "record_cost", lambda entry: recorded.append(dict(entry)))
    usage = Usage(input_tokens=10, output_tokens=5)
    gateway, _ = _gateway({"a": [reply("x", usage=usage)], "b": ["no usage"], "c": [reply("z", usage=usage)]},
                          storage=store)
    gateway.complete("large", _req())
    gateway.complete("b", _req("y" * 400))
    gateway.complete("small", _req())
    first, second, third = recorded
    assert first == {"scope": "large", "usd": pytest.approx((10 * 3 + 5 * 15) / 1e6), "ts": NOON, "model": "a",
                     "target": "large", "input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 0,
                     "cache_write_tokens": 0, "estimated": False, "priced": True}
    assert second["estimated"] is True and second["input_tokens"] >= 100 and second["usd"] > 0
    assert (third["scope"], third["usd"], third["priced"]) == ("small", 0.0, False)  # c has no price
    store.close()


def test_daily_cap_blocks_until_local_midnight():
    clock = FakeClock(NOON)
    classes = {"large": {"models": ["a", "b"], "daily_cap_usd": 0.001}, "small": ["c", "b"]}
    usage = Usage(input_tokens=1000)  # 0.003 USD at a's price
    gateway, fakes = _gateway({"a": [reply("x", usage=usage), "next day"]}, config=_config(classes=classes),
                              clock=clock)
    gateway.complete("large", _req())
    with pytest.raises(CostCapExceeded) as info:
        gateway.complete("large", _req())
    error = info.value
    assert (error.class_name, error.cap, error.kind, error.retryable) == ("large", 0.001, "cost_cap", False)
    assert error.spent == pytest.approx(0.003) and isinstance(error, ProviderError)
    assert error.resets_at == datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC).timestamp()
    with pytest.raises(CostCapExceeded):
        gateway.complete("a", _req())  # a model id of a capped class is capped too
    assert len(fakes["a"].requests) == 1  # checked before dispatch
    clock.set(error.resets_at)
    assert _text(gateway.complete("large", _req())) == "next day"


def test_daily_cap_survives_a_restart(tmp_path):
    path = tmp_path / "ledger.db"
    classes = {"large": {"models": ["a", "b"], "daily_cap_usd": 0.001}, "small": ["c", "b"]}
    config = _config(classes=classes)
    with SqliteStorage(path) as store:
        gateway, _ = _gateway({"a": [reply("x", usage=Usage(input_tokens=1000))]}, config=config, storage=store)
        gateway.complete("large", _req())
    with SqliteStorage(path) as store:  # a new process: same file, same day
        gateway, _ = _gateway({"a": ["never"]}, config=config, storage=store)
        assert gateway.spent_today("large") == pytest.approx(0.003)
        with pytest.raises(CostCapExceeded):
            gateway.complete("large", _req())


def test_day_boundary_follows_the_configured_zone():
    sofia = datetime.timezone(datetime.timedelta(hours=2))
    late = datetime.datetime(2026, 11, 30, 23, 30, tzinfo=sofia).timestamp()
    start, end = day_bounds(late, sofia)
    assert start == datetime.datetime(2026, 11, 30, tzinfo=sofia).timestamp() and end - start == 86400
    utc_start, _ = day_bounds(late, datetime.UTC)  # 21:30 UTC: same calendar day there
    assert utc_start == datetime.datetime(2026, 11, 30, tzinfo=datetime.UTC).timestamp()
    local_start, local_end = day_bounds(late, None)  # the system's zone
    assert local_start <= late < local_end


def test_a_capped_class_must_price_its_models():
    classes = {"large": ["a", "b"], "small": {"models": ["c", "b"], "daily_cap_usd": 1.0}}
    with pytest.raises(ConfigError, match="classes.small has daily_cap_usd but model 'c' has no price"):
        _gateway({}, config=_config(classes=classes))


def test_options_are_checked():
    config = _config()
    with pytest.raises(ConfigError, match="provider 'fake' needs GatewayOptions.providers"):
        Gateway(config, GatewayOptions(providers={"a": FakeProvider([])}))
    with pytest.raises(ConfigError, match="unknown model 'zz'"):
        _gateway({"zz": []})
    with pytest.raises(TypeError):
        Gateway({"models": {}})  # type: ignore[arg-type]


# --- provider binding ------------------------------------------------------------------------------------------

def test_provider_binding_satisfies_the_protocol_and_runs_the_loop():
    gateway, fakes = _gateway({"a": [_err("server", 500)], "b": ["through the gateway"]})
    bound = gateway.provider("large")
    assert isinstance(bound, Provider) and "large" in repr(bound)
    result = rexlib.run(bound, [ChatMessage.user("hi")])
    assert result.text == "through the gateway" and result.status.value == "complete"
    fakes["a"].script.append("streamed through the gateway")  # a is cooling down: b first, then a
    fakes["b"].script.append("from b")
    assert "".join(c.content or "" for c in bound.stream(_req())) == "from b"  # ST2: streaming is routed too


def test_owned_ledger_is_closed_by_close_and_by_with():
    with _gateway({"a": ["x"]})[0] as gateway:
        gateway.complete("large", _req())
        assert gateway.spent_today("large") > 0
    with pytest.raises(Exception):
        gateway.spent_today("large")  # the in-memory ledger is closed


# --- review fixes (Opus review of a983bb0) ------------------------------------------------------------------------

def test_a_model_id_target_honours_every_capped_class_listing_it():
    models = {"x": {"provider": "fake", "price": {"in": 1000.0, "out": 0}}}
    classes = {"free": ["x"], "capped": {"models": ["x"], "daily_cap_usd": 1.0}}  # free listed first
    store = SqliteStorage()
    gateway, fakes = _gateway({"x": [reply("one", usage=Usage(input_tokens=1000)), "never"]},
                              config=_config(models, classes), storage=store)
    gateway.complete("x", _req())  # 1 USD: charged to the capped class, not to "free"
    assert gateway.spent_today("capped") == pytest.approx(1.0) and gateway.spent_today("free") == 0.0
    with pytest.raises(CostCapExceeded) as info:
        gateway.complete("x", _req())
    assert info.value.class_name == "capped" and len(fakes["x"].requests) == 1
    store.close()


def test_options_repr_never_shows_the_environment():
    options = GatewayOptions(env={"ANTHROPIC_API_KEY": SECRET})
    assert SECRET not in repr(options) and "env" not in repr(options)
    gateway, _ = _gateway({}, env={"K": SECRET})
    assert SECRET not in repr(gateway) and SECRET not in repr(gateway.options)


def test_a_shorter_cooldown_never_cuts_a_longer_one():
    clock = FakeClock(NOON)
    script = {"a": [_err("rate_limit", 429, retry_after=600.0), _err("timeout")], "b": ["b1"]}
    gateway, fakes = _gateway(script, clock=clock)
    gateway.complete("large", _req())  # a: 600 s
    with pytest.raises(ProviderError, match="timeout"):
        gateway.complete("a", _req())  # a alone, cooling -> tried anyway, times out (would be 30 s)
    assert len(fakes["a"].requests) == 2
    clock.advance(31)
    assert not gateway.healthy("a")  # still inside the 600 s
    clock.advance(600 - 31)
    assert gateway.healthy("a")


def test_cooldowns_use_the_monotonic_clock_and_costs_the_wall_clock():
    wall, mono = FakeClock(NOON), FakeClock(5.0)
    fakes = {"a": FakeProvider([_err("server", 500)]), "b": FakeProvider(["b"]), "c": FakeProvider([])}
    store = SqliteStorage()
    gateway = Gateway(_config(), GatewayOptions(providers=fakes, clock=wall, monotonic=mono, storage=store))
    gateway.complete("large", _req())
    wall.advance(3600)  # wall time jumps: the cooldown does not move
    assert not gateway.healthy("a")
    mono.advance(30)
    assert gateway.healthy("a")
    assert store.spent("large", NOON) > 0 and store.spent("large", NOON + 1) == 0.0  # cost ts = wall clock
    store.close()


class _BrokenStore(SqliteStorage):
    def __init__(self, fail):
        super().__init__()
        self.fail = fail

    def spent(self, scope, since):
        if self.fail == "spent":
            raise StorageError("database is locked")
        return super().spent(scope, since)

    def record_cost(self, entry):
        if self.fail == "record":
            raise StorageError("disk full")
        super().record_cost(entry)


def test_a_ledger_failure_before_dispatch_sends_nothing():
    classes = {"large": {"models": ["a", "b"], "daily_cap_usd": 5.0}, "small": ["c", "b"]}
    store = _BrokenStore("spent")
    gateway, fakes = _gateway({"a": ["never"]}, config=_config(classes=classes), storage=store)
    with pytest.raises(LedgerError) as info:
        gateway.complete("large", _req())
    error = info.value
    assert error.kind == "storage" and not error.retryable and error.completion is None
    assert isinstance(error.__cause__, StorageError) and fakes["a"].requests == []
    store.close()


def test_a_ledger_failure_after_dispatch_keeps_the_paid_answer():
    store = _BrokenStore("record")
    gateway, _ = _gateway({"a": ["paid answer", "again"]}, storage=store)
    with pytest.raises(LedgerError) as info:
        gateway.complete("large", _req())
    error = info.value
    assert error.kind == "storage" and isinstance(error.__cause__, StorageError)
    assert error.completion is not None and _text(error.completion) == "paid answer"
    result = rexlib.run(gateway.provider("large"), [ChatMessage.user("hi")])
    assert result.status.value == "error" and isinstance(result.error, LedgerError)
    assert _text(result.error.completion) == "again"  # the loop's partial result still holds the paid answer
    store.close()


def test_day_bounds_across_a_daylight_saving_change():
    try:
        sofia = zoneinfo.ZoneInfo("Europe/Sofia")
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip("no time zone database (pip install tzdata on Windows)")
    autumn = datetime.datetime(2026, 10, 25, 12, 0, tzinfo=sofia).timestamp()  # clocks go back at 04:00
    start, end = day_bounds(autumn, sofia)
    assert end - start == 25 * 3600
    spring = datetime.datetime(2026, 3, 29, 12, 0, tzinfo=sofia).timestamp()  # clocks go forward at 03:00
    start, end = day_bounds(spring, sofia)
    assert end - start == 23 * 3600


def test_retry_after_is_read_on_529():
    error = http_error(529, "https://api.anthropic.com/v1/messages", b"overloaded", {"Retry-After": "45"})
    assert (error.kind, error.retry_after) == ("server", 45.0)


def test_notice_when_a_capped_class_has_no_persistent_storage():
    classes = {"large": {"models": ["a", "b"], "daily_cap_usd": 5.0}, "small": ["c", "b"]}
    notices: list[str] = []
    _gateway({}, config=_config(classes=classes), notice=notices.append)
    assert notices == ["classes large have a daily cap but no storage: what they spend is kept in memory only and "
                       "forgotten at exit (pass GatewayOptions.storage)"]
    notices.clear()
    with SqliteStorage() as store:
        _gateway({}, config=_config(classes=classes), notice=notices.append, storage=store)
    assert notices == []


def test_non_string_environment_values_count_as_missing():
    gateway, _ = _gateway({}, config=_keyed_config(), env={"K1_KEY": 123, "K2_KEY": None})  # type: ignore[dict-item]
    assert not gateway.healthy("k1") and not gateway.healthy("k2")
