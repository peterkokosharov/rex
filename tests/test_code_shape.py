# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""The owner's code-shape rules for production code, as a test.

Production code = ``ai_runtime_rex/``, ``runtime/``, ``orchestrator/``, ``scripts/`` (vendored code and tests
excluded). Rules: a file has at most MAX_FILE_LINES lines, a function or method at most MAX_FUNCTION_LINES lines
(from its ``def`` line to its last line), and at most MAX_PARAMS parameters (``self`` / ``cls`` of a method not
counted; ``*args`` and ``**kwargs`` count as one each).

Today's violations are listed in ALLOWED with their current value, like ``tests/test_layering.py``: a new
violation fails, a listed one that grows fails, and a listed one that shrinks or disappears fails too until its
entry is lowered or deleted (so the list only ever gets shorter).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRODUCTION = ("ai_runtime_rex", "runtime", "orchestrator", "scripts")
EXCLUDED_PARTS = {"__pycache__", "vendor", "tests"}
MAX_FILE_LINES = 500
MAX_FUNCTION_LINES = 60
MAX_PARAMS = 7

# (rule, "path" or "path::Qualified.name") -> current value. Lower or delete entries as the cleanup fixes them.
ALLOWED: dict[tuple[str, str], int] = {
    ("function-params", "ai_runtime_rex/api.py::Agent.__init__"): 9,
    ("file-lines", "ai_runtime_rex/core/acp/server.py"): 602,
    ("function-lines", "ai_runtime_rex/core/acp/server.py::ACPServer._prompt_worker"): 74,
    ("function-lines", "ai_runtime_rex/core/agent/context.py::compact_messages"): 78,
    ("function-lines", "ai_runtime_rex/core/agent/instructions.py::load_instructions"): 62,
    ("function-params", "ai_runtime_rex/core/agent/loop.py::AgentLoop.__init__"): 20,
    ("function-lines", "ai_runtime_rex/core/agent/loop.py::AgentLoop.__init__"): 84,
    ("function-lines", "ai_runtime_rex/core/config/schema.py::create_runtime_schema"): 61,
    ("file-lines", "ai_runtime_rex/core/guard/__init__.py"): 515,
    ("function-lines", "ai_runtime_rex/core/guard/__init__.py::GuardClient._send_request"): 79,
    ("function-lines", "ai_runtime_rex/core/llm/models.py::ModelRegistry._register_defaults"): 290,
    ("file-lines", "ai_runtime_rex/core/mcp/__init__.py"): 579,
    ("function-params", "ai_runtime_rex/core/mcp/cliconfig.py::apply"): 8,
    ("function-lines", "ai_runtime_rex/core/mcp/cliconfig.py::parse_file"): 64,
    ("file-lines", "ai_runtime_rex/core/permissions/bash_parse.py"): 805,
    ("file-lines", "ai_runtime_rex/core/permissions/rules.py"): 599,
    ("function-lines", "ai_runtime_rex/core/rex.py::REX.run_agent"): 63,
    ("file-lines", "ai_runtime_rex/core/tools/bash.py"): 666,
    ("function-params", "ai_runtime_rex/core/tools/bash.py::resolve_shell"): 11,
    ("function-lines", "ai_runtime_rex/core/tools/bash.py::run_tree"): 88,
    ("function-lines", "ai_runtime_rex/core/tools/engines/merger.py::merge_results"): 65,
    ("function-lines", "ai_runtime_rex/core/tools/fileops.py::FileOpsTool.__init__"): 70,
    ("function-lines", "ai_runtime_rex/core/tools/fileops.py::FileOpsTool._exec_local"): 97,
    ("function-lines", "ai_runtime_rex/core/tools/git.py::GitTool.__init__"): 71,
    ("function-lines", "ai_runtime_rex/core/tools/git.py::GitTool._exec_local"): 66,
    ("function-params", "ai_runtime_rex/runtime/embed.py::Session.__init__"): 11,
    ("function-params", "ai_runtime_rex/runtime/embed.py::serve_acp"): 9,
    ("function-params", "ai_runtime_rex/runtime/envconfig.py::env_config"): 10,
    ("function-params", "ai_runtime_rex/runtime/envconfig.py::resolve_endpoint"): 11,
    ("function-lines", "ai_runtime_rex/runtime/envconfig.py::resolve_endpoint"): 112,
    ("file-lines", "orchestrator/orchestrator.py"): 588,
    ("function-lines", "orchestrator/orchestrator.py::Orchestrator._run_subagent"): 75,
    ("function-lines", "orchestrator/orchestrator.py::Orchestrator.spawn_subagent"): 79,
    ("function-lines", "orchestrator/taskspawn.py::TaskSpawnTool.execute"): 76,
    ("function-lines", "runtime/commands.py::register_runtime_commands"): 103,
    ("function-lines", "runtime/oneshot.py::run_oneshot"): 129,
    ("file-lines", "scripts/claude_cli_gateway.py"): 1672,
    ("function-lines", "scripts/claude_cli_gateway.py::GatewayHandler.do_POST"): 85,
    ("function-params", "scripts/claude_cli_gateway.py::_nudge_once"): 8,
    ("function-params", "scripts/claude_cli_gateway.py::build_command"): 8,
    ("function-lines", "scripts/claude_cli_gateway.py::main"): 83,
    ("function-params", "scripts/claude_cli_gateway.py::make_server"): 9,
    ("function-lines", "scripts/claude_cli_gateway.py::render_tool_prompt"): 73,
    ("function-params", "scripts/claude_cli_gateway.py::run_tool_turn"): 9,
    ("file-lines", "scripts/install_ai_rex.py"): 612,
    ("function-lines", "scripts/install_ai_rex.py::main"): 65,
}


def _files():
    for top in PRODUCTION:
        for path in sorted((ROOT / top).rglob("*.py")):
            if not EXCLUDED_PARTS.intersection(path.relative_to(ROOT).parts):
                yield path


def param_count(fn: ast.FunctionDef | ast.AsyncFunctionDef, in_class: bool) -> int:
    a = fn.args
    positional = [x.arg for x in a.posonlyargs + a.args]
    count = len(positional) + len(a.kwonlyargs) + (a.vararg is not None) + (a.kwarg is not None)
    if in_class and positional and positional[0] in ("self", "cls"):
        count -= 1
    return count


def _functions(node: ast.AST, prefix: str = ""):
    """Yield (qualified name, node, defined directly in a class) for every function, nested ones included."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + child.name
            yield name, child, isinstance(node, ast.ClassDef)
            yield from _functions(child, name + ".")
        elif isinstance(child, ast.ClassDef):
            yield from _functions(child, prefix + child.name + ".")
        else:
            yield from _functions(child, prefix)


def scan_source(rel: str, source: str) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    lines = len(source.splitlines())
    if lines > MAX_FILE_LINES:
        found[("file-lines", rel)] = lines
    for name, fn, in_class in _functions(ast.parse(source, filename=rel)):
        key = f"{rel}::{name}"
        length = fn.end_lineno - fn.lineno + 1
        if length > MAX_FUNCTION_LINES:
            found[("function-lines", key)] = max(length, found.get(("function-lines", key), 0))
        params = param_count(fn, in_class)
        if params > MAX_PARAMS:
            found[("function-params", key)] = max(params, found.get(("function-params", key), 0))
    return found


def scan() -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for path in _files():
        found.update(scan_source(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")))
    return found


def test_no_new_or_grown_code_shape_violations():
    found = scan()
    problems = [f"{k}: {v} (allowed {ALLOWED.get(k, 'none')})" for k, v in sorted(found.items())
                if v > ALLOWED.get(k, 0)]
    assert not problems, "code-shape rules broken (fix the code, do not raise ALLOWED):\n" + "\n".join(problems)


def test_allow_list_has_no_stale_or_loose_entries():
    found = scan()
    stale = [f"{k}: allows {v}, found {found.get(k, 'no violation')}" for k, v in sorted(ALLOWED.items())
             if found.get(k, 0) < v]
    assert not stale, "violation fixed or shrunk: lower or delete these ALLOWED entries:\n" + "\n".join(stale)


def test_scanner_counts_lines_and_parameters():
    body = "\n".join(f"    x{i} = {i}" for i in range(MAX_FUNCTION_LINES))
    source = (f"def long():\n{body}\n"
              "def many(a, b, c, d, e, f, g, *args, **kw):\n    pass\n"
              "class K:\n    def method(self, a, b, c, d, e, f, g):\n        pass\n"
              "    def wide(self, a, b, c, d, e, f, g, h):\n        def inner(a, b, c, d, e, f, g, h):\n"
              "            pass\n")
    found = scan_source("x.py", source)
    assert found == {("function-lines", "x.py::long"): MAX_FUNCTION_LINES + 1,
                     ("function-params", "x.py::many"): 9,
                     ("function-params", "x.py::K.wide"): 8,
                     ("function-params", "x.py::K.wide.inner"): 8}
    assert scan_source("big.py", "x = 1\n" * (MAX_FILE_LINES + 1)) == {("file-lines", "big.py"): MAX_FILE_LINES + 1}
