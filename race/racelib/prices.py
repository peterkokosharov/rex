# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Token totals per model and per role, and their would-cost in USD from race/prices.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path

PRICE_FILE = Path(__file__).resolve().parent.parent / "prices.toml"
KEYS = ("input", "output", "cache_read", "cache_write")


def load_prices(path: Path = PRICE_FILE) -> dict:
    """{model table name: row}; a missing or broken file gives {} (all costs become unknown)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    models = data.get("models", {})
    return {name: row for name, row in models.items() if isinstance(row, dict)}


def price_of(model: str, prices: dict) -> dict | None:
    """The row for a model name as kiko lists it, or None. A row without input and output has no price."""
    row = prices.get(model)
    if row is None:
        row = next((r for r in prices.values() if model in r.get("aliases", [])), None)
    if row is None:
        row = next((r for r in prices.values() if any(m in model.lower() for m in r.get("match", []))), None)
    if row is None or row.get("input") is None or row.get("output") is None:
        return None
    return row


def _vals(usage: dict) -> dict:
    if "input_tokens" in usage or "output_tokens" in usage:  # Anthropic: input excludes cache reads/writes
        return {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
                "cache_read": usage.get("cache_read_input_tokens", 0),
                "cache_write": usage.get("cache_creation_input_tokens", 0)}
    cached = usage.get("cached_tokens", 0)  # OpenAI: prompt_tokens includes the cached part
    return {"input": usage.get("prompt_tokens", 0) - cached, "output": usage.get("completion_tokens", 0),
            "cache_read": cached, "cache_write": 0}


def _cost(counts: dict, price: dict | None) -> float | None:
    if price is None:
        return None
    total = 0.0
    for key in KEYS:
        rate = price.get(key)
        total += counts[key] * (price["input"] if rate is None else rate) / 1e6
    return round(total, 4)


def sum_tokens(usage: list[dict], prices: dict | None = None) -> dict:
    """Totals by model and by role (requests, input, output, cache_read, cache_write; cost_usd or None)."""
    prices = load_prices() if prices is None else prices
    out: dict = {"by_model": {}, "by_role": {}}
    for row in usage:
        vals = _vals(row.get("usage") or {})
        for group, key in (("by_model", row.get("model") or "?"), ("by_role", row.get("role") or "?")):
            tot = out[group].setdefault(key, {"requests": 0, **dict.fromkeys(KEYS, 0)})
            tot["requests"] += 1
            for name, value in vals.items():
                tot[name] += value
    for model, tot in out["by_model"].items():
        tot["cost_usd"] = _cost(tot, price_of(model, prices))
    costs = [t["cost_usd"] for t in out["by_model"].values()]
    out["cost_usd"] = round(sum(costs), 4) if costs and None not in costs else None
    return out
