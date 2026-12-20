# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Honest toy test: pins the exact result, so every mutant of add dies."""
from src.calc_c00 import add

KIT_COVERS = ("src/calc_c00.py::add",)


def test_add():
    assert add(2, 3) == 5
