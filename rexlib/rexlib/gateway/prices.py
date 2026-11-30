# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``ModelPrices``: the price table of the gateway, one entry per model id and one per class.

    prices = ModelPrices.from_config(config)               # the table the Gateway charges with (gateway.prices)
    prices.price("sonnet")                                 # Price(input=3.0, output=15.0, ...) or None (unpriced)
    prices.price("large")                                  # the highest member price, field by field
    rexlib.run(gateway.provider("large"), messages,
               options=RunOptions(limits=Limits(cost_cap_usd=0.5), prices=prices.for_target("large")))

A class's entry is the highest price of its members, field by field (input, output, cache read, cache write), so
a loop's cost limit can check a conservative bound before it knows which model of the class serves (rexlib design
2.1, "Costs"). A class with an unpriced member has no bound (``price`` returns None, ``for_target`` refuses it).
``from_config`` also knows each entry's upstream model name (the name an answer may carry); when several entries
share one, their highest price is used.

``ModelPrices`` and ``TargetPrice`` are price tables for ``RunOptions.prices`` (the ``rexlib.loop.PriceTable``
protocol: ``cost(usage, model) -> USD``). ``cost`` refuses an unknown or unpriced name with a ``ValueError``
rather than count 0 USD (a cost limit must not have a hole). The table is read-only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from rexlib.messages import Usage

from .config import GatewayConfig, Price
from .costs import cost_usd


@dataclass(frozen=True, slots=True)
class TargetPrice:
    """The price of one target (a model id, or a class at its highest member price); ``cost`` ignores the model
    name an answer carries and always charges this price (the conservative bound for a loop)."""

    target: str
    price: Price

    def cost(self, usage: Usage, model: str | None = None) -> float:
        """USD of ``usage`` at this target's price."""
        return cost_usd(self.price, usage)


class ModelPrices:
    """Read-only price table: ``models`` (model id -> ``Price`` or None = unpriced), ``classes`` (class name ->
    member model ids), ``aliases`` (another name, e.g. an upstream model name -> model ids)."""

    def __init__(self, models: Mapping[str, Price | None], classes: Mapping[str, Sequence[str]] | None = None, *,
                 aliases: Mapping[str, Sequence[str]] | None = None) -> None:
        for model_id, price in models.items():
            if not isinstance(model_id, str) or not (price is None or isinstance(price, Price)):
                raise TypeError("ModelPrices models: model id (str) -> Price or None")
        self._models: Mapping[str, Price | None] = MappingProxyType(dict(models))
        self._classes = MappingProxyType(_members(classes or {}, self._models, "class"))
        self._aliases = MappingProxyType(_members(aliases or {}, self._models, "alias"))

    @classmethod
    def from_config(cls, config: GatewayConfig) -> ModelPrices:
        """The table of a ``GatewayConfig``: each model's ``price``, each class's members, upstream names."""
        upstream: dict[str, list[str]] = {}
        for model_id, model in config.models.items():
            upstream.setdefault(model.model, []).append(model_id)
        return cls({m: e.price for m, e in config.models.items()},
                   {n: c.models for n, c in config.classes.items()}, aliases=upstream)

    def __repr__(self) -> str:
        return f"ModelPrices(models={list(self._models)!r}, classes={list(self._classes)!r})"

    def __contains__(self, name: object) -> bool:
        return name in self._models or name in self._classes or name in self._aliases

    def names(self) -> tuple[str, ...]:
        """The model ids, then the class names (the aliases are not listed)."""
        return (*self._models, *self._classes)

    def price(self, name: str) -> Price | None:
        """The ``Price`` of a model id, a class (its highest member price, field by field) or an alias; a name that
        is several of these (a model id that is also another entry's upstream name) gets the highest price of all
        the entries it names. None when any of them is unpriced; ``ValueError`` for an unknown name."""
        members = {name} if name in self._models else set()
        members.update(self._classes.get(name, ()), self._aliases.get(name, ()))
        if not members:
            raise ValueError(f"no price entry for {_show(name)}; known: {', '.join(self.names())}")
        return highest(self._models[m] for m in sorted(members))

    def cost(self, usage: Usage, model: str | None) -> float:
        """USD of ``usage`` at the price of ``model`` (a model id, class or alias); ``ValueError`` when the name is
        missing, unknown or unpriced."""
        if model is None:
            raise ValueError("ModelPrices.cost needs a model name (set RunOptions.model, or use for_target)")
        return cost_usd(self._priced(model), usage)

    def for_target(self, target: str) -> TargetPrice:
        """The fixed price of ``target`` for ``RunOptions.prices``; ``ValueError`` when it is unknown or has no
        price (an unpriced model, or a class with an unpriced member)."""
        return TargetPrice(target, self._priced(target))

    def _priced(self, name: str) -> Price:
        price = self.price(name)
        if price is None:
            raise ValueError(f"{_show(name)} has no price (a model without a price, or a class with one)")
        return price


def highest(prices: Iterable[Price | None]) -> Price | None:
    """The highest of ``prices`` field by field; None when any of them is None (or there is none)."""
    known = list(prices)
    if not known or any(p is None for p in known):
        return None
    fields = [p for p in known if p is not None]
    return Price(max(p.input for p in fields), max(p.output for p in fields),
                 max(p.cache_read for p in fields), max(p.cache_write for p in fields))


def _members(table: Mapping[str, Sequence[str]], models: Mapping[str, Price | None],
             what: str) -> dict[str, tuple[str, ...]]:
    checked: dict[str, tuple[str, ...]] = {}
    for name, members in table.items():
        found = (members,) if isinstance(members, str) else tuple(members)
        unknown = [m for m in found if m not in models]
        if not isinstance(name, str) or not found or unknown:
            raise ValueError(f"ModelPrices {what} {_show(name)} must list known model ids")
        checked[name] = found
    return checked


def _show(name: object) -> str:
    text = str(name)
    return repr(text if len(text) <= 40 else text[:40] + "...")
