# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Output meant to be shared never carries the host name, the user name or the home folder path."""

from __future__ import annotations

import getpass
import platform
import re
from dataclasses import dataclass, field
from pathlib import Path

SECRET_SHAPES = re.compile(r"(sk-[A-Za-z0-9_-]{8,}|gh[pous]_[A-Za-z0-9]{20,}|github_pat_\w+|AKIA[0-9A-Z]{12,}"
                           r"|xox[a-z]-[\w-]+|Bearer\s+\S+|-----BEGIN[^\n]*|\b[A-Fa-f0-9]{40,}\b)")


@dataclass
class Scrubber:
    home: str | None = None
    user: str | None = None
    host: str | None = None
    _rules: list = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.home:
            variants = {self.home, self.home.replace("\\", "/"), self.home.replace("/", "\\")}
            for variant in sorted(variants, key=len, reverse=True):
                self._rules.append((re.compile(re.escape(variant.rstrip("/\\")), re.IGNORECASE), "~"))
        for value, label in ((self.user, "<user>"), (self.host, "<host>")):
            if value and len(value) >= 2:
                self._rules.append((re.compile(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])",
                                               re.IGNORECASE), label))

    @classmethod
    def from_environment(cls) -> "Scrubber":
        try:
            user = getpass.getuser()
        except Exception:  # noqa: BLE001
            user = None
        return cls(home=str(Path.home()), user=user, host=platform.node() or None)

    def text(self, value: str) -> str:
        for pattern, replacement in self._rules:
            value = pattern.sub(replacement, value)
        return SECRET_SHAPES.sub("[refused]", value)

    def data(self, value):
        """Deep copy of a JSON-like structure with every string scrubbed."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self.data(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.data(v) for v in value]
        return value
