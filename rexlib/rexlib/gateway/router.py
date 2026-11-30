# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``Gateway``: a class name (or a model id) -> the model that serves it, with fallback, cooldown and daily caps.

    gateway = Gateway(config, GatewayOptions(storage=open_storage("sqlite:///~/.rex/rex.db")))
    answer = gateway.complete("large", ChatRequest([ChatMessage.user("hi")]))
    result = rexlib.run(gateway.provider("large"), messages)        # any Provider consumer
    gateway.spent_today("large")                                    # USD since local midnight

Routing (rexlib design 2.1; LiteLLM Router model groups, fallbacks and cooldowns): a class is an ordered list of
model ids, primary first. A call tries the models of the class that are not cooling down, in order; when every
usable model is cooling down, all of them are tried in order. A model whose ``key_env`` variable is not set at
call time is skipped (no cooldown; set the variable and the next call uses it); when no model of the target has
its key, the call fails with a ``ProviderError`` of kind ``auth`` naming the models and the variables (never a
value). A target that is a model id uses that model alone and is charged to the first class listing it.

Fallback on retryable errors only (``ProviderError.retryable``: connect errors, timeouts, 408, 429, 5xx including
Anthropic's 529): the model cools down for ``GatewayConfig.cooldown`` seconds (or the server's ``Retry-After``
when longer) and the next model is tried, each model at most once per call. No fallback on 400, 401/403, TLS
failures or an unparsable answer: they surface at once. When every model failed, the ``ProviderError`` names each
model with its error kind and keeps the last error's kind, status and ``Retry-After``.

Costs: before each call the class's soft daily cap (``daily_cap_usd``) is checked against
``Storage.spent(class, since=local midnight)`` in the ``GatewayConfig.timezone`` zone (``CostCapExceeded``);
after a successful call ``Storage.record_cost`` gets ``{scope: class, usd, ts, model, target, input_tokens,
output_tokens, cache_read_tokens, cache_write_tokens, estimated, priced}``, the USD from the model's ``Price``
(USD per million tokens) and the answer's usage (estimated from the characters when the answer has none). A
model without a price is charged 0 USD (``priced: false``); a class with a daily cap must price all its models.
Without ``GatewayOptions.storage`` the gateway keeps an in-memory SQLite ledger of its own (gone at exit; closed
by ``close()``). A storage failure raises ``StorageError`` (accounting fails closed).

Requests: ``model`` becomes the entry's upstream name; ``max_tokens`` is clamped to ``max_output`` (and set to it
when the request gives none). Streaming through the gateway is step ST2: ``Gateway.provider(target).stream``
raises ``NotImplementedError`` until then. Test with ``GatewayOptions(providers={id: FakeProvider(...)},
env={...}, clock=FakeClock())``: no network.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from rexlib.messages import ChatCompletion, ChatCompletionChunk, Usage
from rexlib.providers.anthropic import AnthropicMessages
from rexlib.providers.base import ChatRequest, Provider
from rexlib.providers.errors import ProviderError
from rexlib.providers.openai import OpenAIChat
from rexlib.storage import SqliteStorage, Storage

from .config import ConfigError, GatewayConfig, ModelConfig, resolve_timezone
from .costs import CostCapExceeded, cost_usd, day_bounds, estimate_usage
from .keys import key_lookup, key_resolver
from .presets import ANTHROPIC, FAKE


@dataclass(frozen=True)
class GatewayOptions:
    """Run-time parts of a ``Gateway`` (the ``GatewayConfig`` holds the configuration).

    ``storage``: where costs go (``None`` = an in-memory SQLite ledger owned by the gateway). ``clock``: POSIX
    seconds (``time.time``), used for cooldowns, cost timestamps and the day boundary; tests pass a fake clock.
    ``env``: where ``key_env`` variables are looked up (``None`` = the process environment, read at call time).
    ``providers``: ready ``Provider`` objects by model id, used instead of building one (required for
    ``provider = "fake"`` entries; tests put ``FakeProvider`` objects here). ``http_backend``: passed to the
    providers the gateway builds. ``notice``: called with a plain sentence when a model's key variable is
    missing at start (never the value)."""

    storage: Storage | None = None
    clock: Callable[[], float] = time.time
    env: Mapping[str, str] | None = None
    providers: Mapping[str, Provider] = field(default_factory=dict)
    http_backend: Any = None
    notice: Callable[[str], None] | None = None


class Gateway:
    """Routes calls by class name or model id (see the module docstring). Safe to share between threads; the
    daily cap is soft (parallel calls can overshoot it)."""

    def __init__(self, config: GatewayConfig, options: GatewayOptions | None = None) -> None:
        if not isinstance(config, GatewayConfig):
            raise TypeError("Gateway needs a GatewayConfig")
        self.config = config
        self.options = GatewayOptions() if options is None else options
        self._tz = resolve_timezone(config.timezone)
        self._lookup = key_lookup(self.options.env)
        _check_caps(config)
        self._providers = _build_providers(config, self.options, self._lookup)
        self._owned = self.options.storage is None
        self._storage: Storage = self.options.storage or SqliteStorage(":memory:", clock=self.options.clock)
        self._cool_until: dict[str, float] = {}
        self._lock = threading.Lock()
        self._announce_missing_keys()

    def __repr__(self) -> str:
        return f"Gateway(targets={list(self.targets())!r})"

    def __enter__(self) -> Gateway:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the in-memory ledger the gateway owns; a storage passed in ``options`` stays open (its owner
        closes it)."""
        if self._owned:
            self._storage.close()

    def targets(self) -> tuple[str, ...]:
        """Every name a caller may ask for: the class names, then the model ids."""
        return self.config.targets()

    def healthy(self, model_id: str) -> bool:
        """True when ``model_id`` has its key (or needs none) and is not cooling down."""
        if model_id not in self.config.models:
            raise ValueError(f"unknown model id {_show(model_id)}; known: {', '.join(self.config.models)}")
        return self._has_key(model_id) and not self._cooling(model_id, self.options.clock())

    def spent_today(self, class_name: str) -> float:
        """USD recorded for ``class_name`` since the last local midnight (``GatewayConfig.timezone``)."""
        if class_name not in self.config.classes:
            raise ValueError(f"unknown class {_show(class_name)}; known: {', '.join(self.config.classes)}")
        start, _ = day_bounds(self.options.clock(), self._tz)
        return self._storage.spent(class_name, start)

    def provider(self, target: str) -> Provider:
        """A ``Provider`` whose ``complete`` routes through this gateway to ``target`` (checked now)."""
        self._route(target)
        return _TargetProvider(self, target)

    def complete(self, target: str, request: ChatRequest) -> ChatCompletion:
        """One answer from the first model of ``target`` that serves it (see the module docstring).

        Raises ``ValueError`` for an unknown target, ``CostCapExceeded`` when the class's daily cap is spent,
        ``ProviderError`` when no model has its key, on a non-retryable error, or when every model failed."""
        scope, members = self._route(target)
        self._check_cap(scope)
        failures: list[tuple[str, ProviderError]] = []
        for model_id in self._order(members):
            model = self.config.models[model_id]
            try:
                completion = self._providers[model_id].complete(_prepare(model, request))
            except ProviderError as exc:
                if not exc.retryable:
                    raise
                self._cool_down(model_id, exc)
                failures.append((model_id, exc))
                continue
            self._charge(scope, target, model, request, completion)
            return completion
        raise _exhausted(target, failures)

    # --- routing ---------------------------------------------------------------------------------------------

    def _route(self, target: str) -> tuple[str, tuple[str, ...]]:
        """(class charged, model ids to try) of a class name or a model id."""
        config = self.config
        if isinstance(target, str) and target in config.classes:
            return target, config.classes[target].models
        if isinstance(target, str) and target in config.models:
            return next(c.name for c in config.classes.values() if target in c.models), (target,)
        raise ValueError(f"unknown target {_show(target)}; known: {', '.join(config.targets())}")

    def _order(self, members: tuple[str, ...]) -> list[str]:
        """Members with their key, those not cooling down first; all of them when every one is cooling."""
        usable = [m for m in members if self._has_key(m)]
        if not usable:
            missing = ", ".join(f"{m} ({self.config.models[m].key_env} not set)" for m in members)
            raise ProviderError(f"no usable model: {missing}", kind=ProviderError.AUTH)
        now = self.options.clock()
        ready = [m for m in usable if not self._cooling(m, now)]
        return ready or usable

    def _has_key(self, model_id: str) -> bool:
        name = self.config.models[model_id].key_env
        return name is None or self._lookup(name) is not None

    def _cooling(self, model_id: str, now: float) -> bool:
        with self._lock:
            return self._cool_until.get(model_id, 0.0) > now

    def _cool_down(self, model_id: str, error: ProviderError) -> None:
        rest = max(self.config.cooldown, error.retry_after or 0.0)
        with self._lock:
            self._cool_until[model_id] = self.options.clock() + rest

    def _announce_missing_keys(self) -> None:
        notice = self.options.notice
        if notice is None:
            return
        for model_id, model in self.config.models.items():
            if not self._has_key(model_id):
                notice(f"model {model_id!r} is skipped while the environment variable {model.key_env} is not set")

    # --- costs -----------------------------------------------------------------------------------------------

    def _check_cap(self, scope: str) -> None:
        cap = self.config.classes[scope].daily_cap_usd
        if cap is None:
            return
        start, end = day_bounds(self.options.clock(), self._tz)
        spent = self._storage.spent(scope, start)
        if spent >= cap:
            raise CostCapExceeded(scope, spent, cap, end)

    def _charge(self, scope: str, target: str, model: ModelConfig, request: ChatRequest,
                completion: ChatCompletion) -> None:
        usage = Usage.from_dict(completion.usage)
        estimated = usage is None
        if usage is None:
            usage = estimate_usage(request, completion)
        usd = cost_usd(model.price, usage) if model.price is not None else 0.0
        self._storage.record_cost({
            "scope": scope, "usd": usd, "ts": self.options.clock(), "model": model.id, "target": target,
            "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens, "cache_write_tokens": usage.cache_write_tokens,
            "estimated": estimated, "priced": model.price is not None})


class _TargetProvider:
    """``Gateway.provider(target)``: the ``Provider`` protocol bound to one target."""

    def __init__(self, gateway: Gateway, target: str) -> None:
        self.gateway = gateway
        self.target = target

    def __repr__(self) -> str:
        return f"GatewayProvider(target={self.target!r})"

    def complete(self, request: ChatRequest) -> ChatCompletion:
        return self.gateway.complete(self.target, request)

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]:
        raise NotImplementedError("streaming through the gateway arrives in rexlib step ST2; use complete()")


def _check_caps(config: GatewayConfig) -> None:
    """A class with a daily cap must price every model it lists (an unpriced model would make the cap a hole)."""
    for name, entry in config.classes.items():
        if entry.daily_cap_usd is None:
            continue
        for model_id in entry.models:
            if config.models[model_id].price is None:
                raise ConfigError(f"classes.{name} has daily_cap_usd but model {model_id!r} has no price")


def _build_providers(config: GatewayConfig, options: GatewayOptions,
                     lookup: Callable[[str], str | None]) -> dict[str, Provider]:
    given = dict(options.providers)
    unknown = sorted(set(given) - set(config.models))
    if unknown:
        raise ConfigError(f"GatewayOptions.providers names unknown model {_show(unknown[0])}")
    built: dict[str, Provider] = {}
    for model_id, model in config.models.items():
        if model_id in given:
            built[model_id] = given[model_id]
        elif model.provider == FAKE:
            raise ConfigError(f"models.{model_id}: provider 'fake' needs GatewayOptions.providers[{model_id!r}]")
        else:
            built[model_id] = _make_provider(config, model, options.http_backend, lookup)
    return built


def _make_provider(config: GatewayConfig, model: ModelConfig, http_backend: Any,
                   lookup: Callable[[str], str | None]) -> Provider:
    key = key_resolver(lookup, model.key_env) if model.key_env is not None else None
    client = AnthropicMessages if model.provider == ANTHROPIC else OpenAIChat
    assert model.base_url is not None  # ModelConfig guarantees a base_url for every provider but 'fake'
    return client(model.base_url, key, model.model, timeout=config.read_timeout,
                  connect_timeout=config.connect_timeout, http_backend=http_backend)


def _prepare(model: ModelConfig, request: ChatRequest) -> ChatRequest:
    """The request for ``model``: its upstream name, ``max_tokens`` clamped to ``max_output``."""
    max_tokens = request.max_tokens
    if model.max_output is not None:
        max_tokens = model.max_output if max_tokens is None else min(max_tokens, model.max_output)
    return dataclasses.replace(request, model=model.model, max_tokens=max_tokens)


def _exhausted(target: str, failures: list[tuple[str, ProviderError]]) -> ProviderError:
    """The error after every model failed: each model with its error kind; the last error's kind and status."""
    last = failures[-1][1]
    tried = ", ".join(f"{model_id} ({error.kind})" for model_id, error in failures)
    error = ProviderError(f"every model of {_show(target)} failed: {tried}; last: {last}", kind=last.kind,
                          status=last.status, retry_after=last.retry_after, detail=last.detail)
    error.__cause__ = last
    return error


def _show(name: object) -> str:
    """A caller's name for a message: ``repr``, cut to 40 characters."""
    text = str(name)
    return repr(text if len(text) <= 40 else text[:40] + "...")
