# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Findings and the one exit-code contract.

Every check adds a finding ``{severity, code, message}``; the exit code is the HIGHEST
severity found. Nothing returns early; USAGE is the only early exit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

EXIT_OK = 0
EXIT_WARN = 1
EXIT_FAIL = 2
EXIT_DB = 3
EXIT_USAGE = 4
EXIT_INTERRUPT = 130

#: severity name -> exit code. ``info`` never changes the exit code.
SEVERITY = {"info": EXIT_OK, "warn": EXIT_WARN, "fail": EXIT_FAIL, "db": EXIT_DB, "usage": EXIT_USAGE}


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    message: str

    def __post_init__(self) -> None:
        if self.severity not in SEVERITY:
            raise ValueError(f"unknown severity: {self.severity!r}")

    def as_dict(self) -> dict:
        return {"severity": self.severity, "code": self.code, "message": self.message}

    def __str__(self) -> str:
        return f"{self.severity}: {self.code}: {self.message}"


def exit_code(findings: Iterable[Finding]) -> int:
    """The highest severity found (0 when there are none)."""
    return max((SEVERITY[f.severity] for f in findings), default=EXIT_OK)
