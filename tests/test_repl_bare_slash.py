# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""A bare ``/`` in the REPL is an unknown command (it raised IndexError out of the loop before)."""

from __future__ import annotations

import io
import sys

import runtime.__main__ as cli
from ai_runtime_rex.core.cli.registry import CommandRegistry
from ai_runtime_rex.core.config import Config


class _Interface:
    def __init__(self, lines):
        self.lines = list(lines)

    def read(self, prompt):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def _run(monkeypatch, lines):
    from ai_runtime_rex.core.cli import ansi
    monkeypatch.setattr(ansi, "_enabled", False, raising=False)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = cli._repl_loop(_Interface(lines), CommandRegistry(), Config({}), ansi, lambda: None)
    return code, out.getvalue()


def test_bare_slash_prints_the_unknown_command_help(monkeypatch):
    code, out = _run(monkeypatch, ["/", "  /  "])
    assert code == 0
    assert out.count("Unknown command: /. Use /help") == 2


def test_bare_slash_matches_an_unknown_named_command(monkeypatch):
    _, bare = _run(monkeypatch, ["/"])
    _, named = _run(monkeypatch, ["/nosuch"])
    assert bare.replace("/.", "/nosuch.") == named
