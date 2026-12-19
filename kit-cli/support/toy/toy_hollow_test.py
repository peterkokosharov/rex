# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Hollow toy test: asserts nothing about the result (add(...) equals itself whatever it returns)."""
from src.calc_c00 import add

KIT_COVERS = ("src/calc_c00.py::add",)


def test_add():
    assert add(2, 3) == add(2, 3)
