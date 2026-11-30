# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""With ``REXLIB_TEST_INSTALLED=1`` (the rexlib-wheel CI job) the rexlib tests must run against the installed
wheel: ``rexlib`` has to come from site-packages, never from the checkout. Skipped otherwise."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import rexlib

CHECKOUT = Path(__file__).resolve().parent.parent / "rexlib" / "rexlib"


@pytest.mark.skipif(os.environ.get("REXLIB_TEST_INSTALLED") != "1", reason="only for the installed-wheel run")
def test_rexlib_comes_from_site_packages():
    origin = Path(rexlib.__file__).resolve()
    assert "site-packages" in origin.parts, f"rexlib imported from {origin}, not from an install"
    assert CHECKOUT not in origin.parents
    assert (origin.parent / "py.typed").is_file()
