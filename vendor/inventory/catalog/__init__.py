# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The tool catalog: a flat table of ``ToolSpec`` rows. One module per tier or group."""

from __future__ import annotations

from .core import CORE
from .p0_more import MORE
from .p1 import P1
from .browsers import BROWSERS
from .sonar import SONAR_ROWS
from .virt import VIRT
from .spec import CATEGORIES, ToolSpec

CATALOG: tuple[ToolSpec, ...] = CORE + MORE + SONAR_ROWS + BROWSERS + VIRT + P1

#: Catalog names that are agent hosts (they also get a ``hosts`` row).
DEFAULT_HOSTS = tuple(s.name for s in CATALOG if s.category == "agent")


def by_name(name: str) -> ToolSpec | None:
    return next((s for s in CATALOG if s.name == name), None)


def select(names: list[str] | tuple[str, ...] | None = None, tier: str | None = None) -> list[ToolSpec]:
    """Specs by name (unknown names become a plain PATH lookup row) and/or up to a tier."""
    if names is not None:
        return [by_name(n) or ToolSpec(n, "runtime", tier="P2") for n in names]
    order = ("P0", "P1", "P2")
    limit = order.index(tier) if tier else len(order) - 1
    return [s for s in CATALOG if order.index(s.tier) <= limit]


__all__ = ["CATALOG", "CATEGORIES", "DEFAULT_HOSTS", "ToolSpec", "by_name", "select"]
