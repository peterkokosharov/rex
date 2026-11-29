# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Cognitive-complexity guard for production code (dev tool only, never a runtime dependency).

Uses the ``cognitive_complexity`` package when it is installed in the test venv
(``.venv-test/bin/python -m pip install cognitive_complexity``); the tests skip cleanly when it is not.
Same production file set as ``tests/test_code_shape.py``. Limit: MAX_COMPLEXITY (Sonar's own default is 15; the
owner's cleanup target is 25). Today's violations are in ALLOWED with their current score: a new or grown one
fails, and a listed one that shrank or vanished fails until its entry is lowered or deleted.
"""

from __future__ import annotations

import ast

import pytest

import test_code_shape as shape

cc_api = pytest.importorskip("cognitive_complexity.api", reason="dev-only tool: pip install cognitive_complexity")

MAX_COMPLEXITY = 25

# "path::Qualified.name" -> current score. Lower or delete entries as the cleanup fixes them.
ALLOWED: dict[str, int] = {
    "ai_runtime_rex/core/cli/jsonl_bridge.py::JsonlBridge._reader": 26,
    "ai_runtime_rex/core/cli/render.py::_escape_end": 30,
    "ai_runtime_rex/core/guard/__init__.py::GuardClient._send_request": 26,
    "ai_runtime_rex/core/native/_fallback.py::grep": 26,
    "ai_runtime_rex/core/skills/__init__.py::discover_skills": 28,
    "runtime/commands.py::register_runtime_commands": 28,
    "scripts/claude_cli_gateway.py::GatewayHandler.do_POST": 37,
    "scripts/claude_cli_gateway.py::_native_run": 39,
    "scripts/claude_cli_gateway.py::check_args": 31,
    "scripts/claude_cli_gateway.py::render_tool_prompt": 43,
    "scripts/claude_cli_gateway.py::run_tool_turn": 27,
    "scripts/claude_cli_gateway.py::tool_spec": 32,
    "scripts/claude_cli_gateway.py::validate_envelope": 31,
    "scripts/install_ai_rex.py::find_legacy": 40,
    "scripts/install_ai_rex.py::main": 35,
}


def scan_source(rel: str, source: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for name, fn, _in_class in shape._functions(ast.parse(source, filename=rel)):
        score = cc_api.get_cognitive_complexity(fn)
        if score > MAX_COMPLEXITY:
            key = f"{rel}::{name}"
            found[key] = max(score, found.get(key, 0))
    return found


def scan() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in shape._files():
        found.update(scan_source(path.relative_to(shape.ROOT).as_posix(), path.read_text(encoding="utf-8")))
    return found


def test_no_new_or_grown_cognitive_complexity():
    found = scan()
    problems = [f"{k}: {v} (allowed {ALLOWED.get(k, 'none')})" for k, v in sorted(found.items())
                if v > ALLOWED.get(k, 0)]
    assert not problems, f"cognitive complexity over {MAX_COMPLEXITY} (fix the code, do not raise ALLOWED):\n" + \
        "\n".join(problems)


def test_allow_list_has_no_stale_or_loose_entries():
    found = scan()
    stale = [f"{k}: allows {v}, found {found.get(k, 'no violation')}" for k, v in sorted(ALLOWED.items())
             if found.get(k, 0) < v]
    assert not stale, "violation fixed or shrunk: lower or delete these ALLOWED entries:\n" + "\n".join(stale)


def test_scanner_scores_nested_branches():
    flat = "def f(x):\n    return x\n"
    nest = "def g(x):\n" + "".join("    " * (i + 1) + "if x:\n" for i in range(9)) + "    " * 10 + "return x\n"
    assert scan_source("x.py", flat) == {}
    assert scan_source("x.py", nest) == {"x.py::g": sum(range(1, 10))}
