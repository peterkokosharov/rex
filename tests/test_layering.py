# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Layering safety net (cleanup plan step 2): an AST scan of the import graph and of forbidden calls.

Today's violations (architecture doc C1-C18) are listed in ALLOWED so the test is green now; it fails on any NEW
violation, and also when an allowed one disappears (so every cleanup step must delete its lines from ALLOWED).
Step 12: the engine (``ai_runtime_rex.core``) must never import ``ai_runtime_rex.extras`` (no allowance); the old
paths of the moved modules are served by ``ai_runtime_rex._shim`` at the namespace root, not by files in core.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "ai_runtime_rex"
ENGINE = PKG / "core"
FIRST_PARTY = {"ai_runtime_rex", "runtime", "runtimelib", "rex_runtime_lib", "orchestrator", "kikolib", "guard",
               "rexlib"}
UI_PACKAGES = {"ai_runtime_rex.core.cli"}
# Dependency rank inside core: a module may import its own rank or lower. Upward imports are violations.
RANK = {
    "config": 0, "logging": 0, "procutil": 0, "trust": 0, "security": 0, "native": 0, "llm": 1, "tools": 1,
    "guard": 1, "permissions": 1, "hooks": 1, "mcp": 1, "skills": 1, "session": 1, "profiles": 1, "agent": 2,
    "acp": 3, "cli": 4,
}
EXTRAS = "ai_runtime_rex.extras"

# (rule, repo-relative file) -> (number of violations allowed, why). Delete entries as the cleanup fixes them.
ALLOWED: dict[tuple[str, str], tuple[int, str]] = {
    ("engine-imports-ui", "ai_runtime_rex/core/__init__.py"): (1, "C1/C16"),
    ("engine-imports-ui", "ai_runtime_rex/core/acp/server.py"): (1, "C1/C16"),
    ("library-atexit.register", "ai_runtime_rex/core/agent/loop.py"): (1, "C4"),
    ("library-atexit.register", "ai_runtime_rex/core/permissions/allow_buffer.py"): (1, "C4"),
    ("library-print", "ai_runtime_rex/core/agent/gate.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/agent/instructions.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/agent/loop.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/config/paths.py"): (3, "C5"),
    ("library-print", "ai_runtime_rex/core/guard/__init__.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/hooks/__init__.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/mcp/cliconfig.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/permissions/allow_buffer.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/profiles/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/skills/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/tools/mcp_tool.py"): (2, "C5"),
    ("library-print", "ai_runtime_rex/core/trust.py"): (1, "C5"),
    ("library-signal.signal", "ai_runtime_rex/core/agent/loop.py"): (1, "C3"),
    ("third-party-import", "ai_runtime_rex/core/cli/readline.py"): (1, "C17 / optional Windows readline"),
    ("third-party-import", "ai_runtime_rex/core/guard/sandbox.py"): (1, "C17 / optional Windows readline"),
    ("upward-import", "ai_runtime_rex/core/acp/server.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/config/paths.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/hooks/__init__.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/profiles/cli.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/session/__init__.py"): (1, "C11/C13 layering upside down"),
}


def _modules(base: Path):
    for path in sorted(base.rglob("*.py")):
        if "__pycache__" not in path.parts:
            yield path


def _dotted(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports(path: Path):
    """Yield (absolute module name, lineno) for every import, lazy ones included."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    pkg = _dotted(path) if path.name == "__init__.py" else _dotted(path).rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                base = base[: len(base) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            yield mod, node.lineno
            for alias in node.names:  # "from pkg import sub" may import a submodule
                candidate = ROOT.joinpath(*mod.split("."), alias.name)
                if candidate.is_dir() or candidate.with_suffix(".py").is_file():
                    yield f"{mod}.{alias.name}", node.lineno


def _area(dotted: str) -> str | None:
    parts = dotted.split(".")
    if parts[:2] == ["ai_runtime_rex", "core"] and len(parts) > 2:
        return parts[2]
    return None


def _calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == "print":
                yield "print", node.lineno
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                if (f.value.id, f.attr) in {("signal", "signal"), ("atexit", "register")}:
                    yield f"{f.value.id}.{f.attr}", node.lineno


def scan() -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}

    def add(rule: str, path: Path, detail: str) -> None:
        found.setdefault((rule, path.relative_to(ROOT).as_posix()), []).append(detail)

    stdlib = sys.stdlib_module_names
    for path in [*_modules(PKG), *_modules(ROOT / "runtime"), *_modules(ROOT / "orchestrator")]:
        for mod, line in _imports(path):
            top = mod.split(".")[0]
            if top and top not in stdlib and top not in FIRST_PARTY:
                add("third-party-import", path, f"{mod}:{line}")
    for path in _modules(ENGINE):
        me = _area(_dotted(path))
        for mod, line in _imports(path):
            if me != "cli" and any(mod == u or mod.startswith(u + ".") for u in UI_PACKAGES):
                add("engine-imports-ui", path, f"{mod}:{line}")
            if me in RANK and mod.startswith("ai_runtime_rex.core.") and _area(mod) in RANK:
                if RANK[_area(mod)] > RANK[me]:
                    add("upward-import", path, f"{mod}:{line}")
            if mod.split(".")[0] in {"runtime", "runtimelib", "rex_runtime_lib", "orchestrator"}:
                add("engine-imports-app-or-shim", path, f"{mod}:{line}")
            if mod == EXTRAS or mod.startswith(EXTRAS + "."):
                add("engine-imports-extras", path, f"{mod}:{line}")
        if me != "cli":
            for what, line in _calls(path):
                add(f"library-{what}", path, f"{what}:{line}")
    return found


def test_no_new_layering_violations():
    found = scan()
    problems = []
    for key, details in sorted(found.items()):
        allowed = ALLOWED.get(key, (0, ""))[0]
        if len(details) > allowed:
            problems.append(f"{key}: {len(details)} found, {allowed} allowed: {details}")
    assert not problems, "new layering violations:\n" + "\n".join(problems)


def test_allow_list_has_no_stale_entries():
    found = scan()
    stale = [f"{k}: allows {n}, found {len(found.get(k, []))}" for k, (n, _) in ALLOWED.items()
             if len(found.get(k, [])) < n]
    assert not stale, "violation fixed: lower or delete these ALLOWED entries:\n" + "\n".join(stale)


def test_engine_does_not_import_extras():
    found = [f"{k[1]}: {v}" for k, v in scan().items() if k[0] == "engine-imports-extras"]
    assert not found, "ai_runtime_rex.core must not import ai_runtime_rex.extras:\n" + "\n".join(found)
    assert not any(k[0] == "engine-imports-extras" for k in ALLOWED)


def test_scanner_finds_planted_calls(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("import signal, atexit\nsignal.signal(2, None)\natexit.register(print)\nprint('x')\n")
    assert {c[0] for c in _calls(bad)} == {"signal.signal", "atexit.register", "print"}
