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

import pytest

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
# The rex TUI (ai_runtime_rex/cli, TUI design 4.1). Only controllers/engine.py imports the engine; views, dialogs,
# managers and kiko panels import the toolkit and cli.commands / cli.theme (views and dialogs among themselves)
# only; nothing in cli imports the plain REPL's package ai_runtime_rex.core.cli or the old private toolkit. The
# toolkit py_vision_free is a vendored, unmodified copy (plan T0): allowed in cli, a third-party import elsewhere.
CLI = "ai_runtime_rex.cli"
CLI_ENGINE_GATE = CLI + ".controllers.engine"
CLI_ENGINE = ("ai_runtime_rex.api", "ai_runtime_rex.core", "ai_runtime_rex.runtime", "ai_runtime_rex.extras",
              "runtime", "runtimelib", "rex_runtime_lib", "lib_runtime_rex", "rexlib", "kikolib", "orchestrator")
# rexlib.container (where the process lives: hints for the renderer) is stdlib-only, core tier and no engine part;
# any cli module may import it (``rex sysinfo``, the Sysinfo dialog). Nothing else of rexlib.
CLI_MAY_IMPORT_LIB = ("rexlib.container",)
CLI_VIEW_GROUPS = ("views", "dialogs", "managers")
CLI_VIEW_MAY_IMPORT = (CLI + ".commands", CLI + ".theme", CLI + ".views", CLI + ".dialogs")
# rex web (design D2): the web server imports the standard library, rex's install paths and the launcher helpers
# (probe, doctor) and the stdlib-only masking (textmask) only; the engine runs only in the child process (``python -m runtime --jsonl``).
WEB = "ai_runtime_rex.web"
WEB_MAY_IMPORT = (WEB, "ai_runtime_rex.cli.paths", "ai_runtime_rex.cli.launch", "ai_runtime_rex.textmask")
TOOLKIT = "py_vision_free"
PRIVATE_TOOLKIT = "py_" + "tvision"  # the old private toolkit (name kept out of the tree)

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
    ("library-print", "ai_runtime_rex/core/mcp/cliconfig.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/permissions/allow_buffer.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/profiles/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/skills/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/tools/mcp_tool.py"): (2, "C5"),
    ("library-print", "ai_runtime_rex/core/trust.py"): (1, "C5"),
    ("library-signal.signal", "ai_runtime_rex/core/agent/sigint.py"): (1, "C3"),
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


def _under(mod: str, *prefixes: str) -> bool:
    return any(mod == p or mod.startswith(p + ".") for p in prefixes)


def cli_rule_hits(dotted: str, imports) -> list[tuple[str, str]]:
    """(rule, "module:line") for the TUI rules of design 4.1, for module ``dotted`` inside ai_runtime_rex.cli."""
    sub = dotted.split(".")[2:]
    is_view = bool(sub) and (sub[0] in CLI_VIEW_GROUPS or (sub[0] == "kiko" and sub[-1].endswith("_panel")))
    hits = []
    for mod, line in imports:
        where = f"{mod}:{line}"
        if _under(mod, "ai_runtime_rex.core.cli"):
            hits.append(("cli-imports-core-cli", where))
        elif _under(mod, *CLI_ENGINE) and dotted != CLI_ENGINE_GATE and not _under(mod, *CLI_MAY_IMPORT_LIB):
            hits.append(("cli-imports-engine", where))
        if _under(mod, PRIVATE_TOOLKIT):
            hits.append(("cli-imports-private-toolkit", where))
        if is_view and _under(mod, CLI) and not _under(mod, *CLI_VIEW_MAY_IMPORT):
            hits.append(("cli-view-imports-app-side", where))
    return hits


def web_rule_hits(imports) -> list[tuple[str, str]]:
    """(rule, "module:line") for a module inside ai_runtime_rex.web: first-party imports other than WEB_MAY_IMPORT."""
    hits = []
    for mod, line in imports:
        top = mod.split(".")[0]
        if mod == "ai_runtime_rex" or top in sys.stdlib_module_names or _under(mod, *WEB_MAY_IMPORT):
            continue
        if top in FIRST_PARTY:
            hits.append(("web-imports-engine", f"{mod}:{line}"))
    return hits


def scan() -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}

    def add(rule: str, path: Path, detail: str) -> None:
        found.setdefault((rule, path.relative_to(ROOT).as_posix()), []).append(detail)

    stdlib = sys.stdlib_module_names
    for path in [*_modules(PKG), *_modules(ROOT / "runtime"), *_modules(ROOT / "orchestrator")]:
        for mod, line in _imports(path):
            top = mod.split(".")[0]
            in_cli = _dotted(path).startswith(CLI + ".") or _dotted(path) == CLI
            if top and top not in stdlib and top not in FIRST_PARTY and not (in_cli and top == TOOLKIT):
                add("third-party-import", path, f"{mod}:{line}")
    for path in _modules(PKG / "cli"):
        for rule, where in cli_rule_hits(_dotted(path), _imports(path)):
            add(rule, path, where)
    for path in _modules(PKG / "web"):
        for rule, where in web_rule_hits(_imports(path)):
            add(rule, path, where)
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


@pytest.mark.parametrize("dotted, mod, rule", [
    ("ai_runtime_rex.cli.views.chat", "ai_runtime_rex.api", "cli-imports-engine"),
    ("ai_runtime_rex.cli.app", "ai_runtime_rex.core.agent", "cli-imports-engine"),
    ("ai_runtime_rex.cli.controllers.agent", "rexlib", "cli-imports-engine"),
    ("ai_runtime_rex.cli.sysinfo", "rexlib.gateway", "cli-imports-engine"),
    ("ai_runtime_rex.cli.sysinfo", "rexlib.containers", "cli-imports-engine"),
    ("ai_runtime_rex.cli.controllers.engine", "ai_runtime_rex.core.cli.render", "cli-imports-core-cli"),
    ("ai_runtime_rex.cli.app", PRIVATE_TOOLKIT + ".widgets", "cli-imports-private-toolkit"),
    ("ai_runtime_rex.cli.dialogs.permission", "ai_runtime_rex.cli.controllers.asker", "cli-view-imports-app-side"),
    ("ai_runtime_rex.cli.kiko.models_panel", "ai_runtime_rex.cli.app", "cli-view-imports-app-side"),
])
def test_cli_rules_catch_planted_imports(dotted, mod, rule):
    assert [r for r, _ in cli_rule_hits(dotted, [(mod, 1)])] == [rule]


@pytest.mark.parametrize("dotted, mod", [
    ("ai_runtime_rex.cli.controllers.engine", "ai_runtime_rex.api"),
    ("ai_runtime_rex.cli.views.chat", "py_vision_free.widgets"),
    ("ai_runtime_rex.cli.views.chat", "ai_runtime_rex.cli.commands"),
    ("ai_runtime_rex.cli.dialogs.permission", "ai_runtime_rex.cli.views.status"),
    ("ai_runtime_rex.cli.app", "ai_runtime_rex.cli.controllers.agent"),
    ("ai_runtime_rex.cli.sysinfo", "rexlib.container"),
    ("ai_runtime_rex.cli.app", "rexlib.container.model"),
])
def test_cli_rules_allow_the_design_imports(dotted, mod):
    assert cli_rule_hits(dotted, [(mod, 1)]) == []


def test_cli_rules_take_no_allowances():
    assert not any(k[0].startswith("cli-") or k[1].startswith("ai_runtime_rex/cli/") for k in ALLOWED)


@pytest.mark.parametrize("mod, hit", [
    ("ai_runtime_rex.core.agent", True), ("ai_runtime_rex.core.cli.jsonl_bridge", True), ("runtime", True),
    ("ai_runtime_rex.api", True), ("rexlib", True), ("ai_runtime_rex.cli.app", True),
    ("ai_runtime_rex.cli.paths", False), ("ai_runtime_rex.cli.launch", False), ("ai_runtime_rex.web.server", False),
    ("ai_runtime_rex", False), ("json", False), ("ai_runtime_rex.textmask", False),
])
def test_web_rule(mod, hit):
    assert bool(web_rule_hits([(mod, 1)])) is hit


def test_web_rule_takes_no_allowances():
    assert not any(k[0].startswith("web-") or k[1].startswith("ai_runtime_rex/web/") for k in ALLOWED)


def test_engine_package_never_imports_the_cli_app():
    """Step 1a: nothing under ai_runtime_rex (lazy imports included) imports the top-level ``runtime`` package."""
    hits = [f"{_dotted(p)}:{line}" for p in _modules(PKG) for name, line in _imports(p)
            if name == "runtime" or name.startswith("runtime.")]
    assert not hits, "ai_runtime_rex must not import the CLI app package runtime:\n" + "\n".join(hits)
