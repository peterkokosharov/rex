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
sys.path.insert(0, str(ROOT / "tools"))
import line_report  # noqa: E402  (layer table and file mapping, shared with the budget test)
PKG = ROOT / "ai_runtime_rex"
ENGINE = PKG / "core"
FIRST_PARTY = {"ai_runtime_rex", "runtime", "kikolib", "guard", "rexlib"}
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
              "runtime", "lib_runtime_rex", "rexlib", "kikolib")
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
    ("third-party-import", "ai_runtime_rex/appkit/sysinfo.py"): (3, "vendored `inventory` loaded by name via importlib"),
    ("third-party-import", "ai_runtime_rex/core/cli/readline.py"): (1, "C17 / optional Windows readline"),
    ("third-party-import", "ai_runtime_rex/core/guard/sandbox.py"): (1, "C17 / optional Windows readline"),
    ("upward-import", "ai_runtime_rex/core/acp/server.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/config/paths.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/hooks/__init__.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/profiles/cli.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/session/__init__.py"): (1, "C11/C13 layering upside down"),
}
ALLOWED_TOTAL = 39  # frozen sum of the counts above: lower it when an entry shrinks, never raise it


def _modules(base: Path):
    for path in sorted(base.rglob("*.py")):
        if "__pycache__" not in path.parts:
            yield path


def _dotted(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _string_import(node: ast.Call) -> str | None:
    """The module name of ``importlib.import_module("x.y")`` / ``import_module("x.y")`` / ``__import__("x.y")``
    when the first argument is a string literal (a computed name cannot be seen by a static scan)."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
    if name not in {"import_module", "__import__"} or not node.args:
        return None
    arg = node.args[0]
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None


def _imports(path: Path):
    """Yield (absolute module name, lineno) for every import, lazy and string-literal ones included."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    pkg = _dotted(path) if path.name == "__init__.py" else _dotted(path).rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            literal = _string_import(node)
            if literal:
                yield literal, node.lineno
        elif isinstance(node, ast.Import):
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
    for path in [*_modules(PKG), *_modules(ROOT / "runtime")]:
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
            if mod.split(".")[0] in {"runtime"}:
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


def _check_total(name: str, table: dict, total: int) -> None:
    """Shrink-only: the sum of an allow-list must equal its frozen total (so it can neither grow nor stay loose)."""
    now = sum(n for n, _ in table.values())
    assert now <= total, f"{name} grew to {now} (frozen total {total}): fix the violation, do not allow it"
    assert now == total, f"{name} shrank to {now}: lower {name}_TOTAL from {total} to {now}"


def test_allow_list_totals_only_shrink():
    _check_total("ALLOWED", ALLOWED, ALLOWED_TOTAL)
    _check_total("RANK_ALLOWED", RANK_ALLOWED, RANK_ALLOWED_TOTAL)
    _check_total("THIRD_PARTY_ALLOWED", THIRD_PARTY_ALLOWED, THIRD_PARTY_ALLOWED_TOTAL)
    _check_total("FRONT_END_ALLOWED", FRONT_END_ALLOWED, FRONT_END_ALLOWED_TOTAL)


def test_total_check_fails_on_growth_and_on_slack():
    with pytest.raises(AssertionError, match="grew"):
        _check_total("X", {"a": (2, "")}, 1)
    with pytest.raises(AssertionError, match="shrank"):
        _check_total("X", {"a": (1, "")}, 2)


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


# ---------------------------------------------------------------------------------------------------------------
# Target layers (layering spec step 2). Rank table and today's file -> layer mapping live in tools/line_report.py.
# A module may import the standard library, a lower-rank layer and its own layer; layers of the same rank (rex_mcp,
# rex_acp, rex_tools; rex_cli, rex_tui, rex_web, rex_gui) never import each other. Function-local imports count.
# ---------------------------------------------------------------------------------------------------------------

def _exists(path: Path, want_dir: bool) -> bool:
    """Case-exact existence (Windows and macOS file systems ignore case: ``core.Config`` is not ``core/config``)."""
    if not (path.is_dir() if want_dir else path.is_file()):
        return False
    return path.name in {p.name for p in path.parent.iterdir()}


def _file_of(mod: str) -> str | None:
    """Repo-relative path of the first-party module ``mod`` (longest existing prefix), or None if not first-party."""
    parts = mod.split(".")
    if parts[0] == "rexlib":
        parts = ["rexlib", "rexlib", *parts[1:]]
    while parts:
        base = "/".join(parts)
        if _exists(ROOT / (base + ".py"), False):
            return base + ".py"
        if _exists(ROOT / base, True):
            return base + "/__init__.py"
        parts.pop()
    return None


def _import_targets(path: Path) -> list[tuple[str, int]]:
    """(module, line) of each import with the implicit parent dropped: ``from a import b`` where a.b is a module
    counts as a.b only (the shared AST scan ``_imports`` reports both)."""
    found = list(_imports(path))
    return [(m, ln) for m, ln in found if not any(m2.startswith(m + ".") and l2 == ln for m2, l2 in found)]


def layer_edges() -> dict[tuple[str, str, str], list[str]]:
    """(src layer, dst layer, importing file) for every first-party import that goes outside its own layer."""
    edges: dict[tuple[str, str, str], list[str]] = {}
    for rel, path in line_report.production_files(ROOT):
        src = line_report.layer_of(rel)
        for mod, line in _import_targets(path):
            target = _file_of(mod)
            dst = line_report.layer_of(target) if target else None
            if src and dst and src != dst:
                edges.setdefault((src, dst, rel), []).append(f"{rel}:{line} -> {mod}")
    return edges


def goes_up(src: str, dst: str) -> bool:
    return line_report.LAYER_RANK[dst] >= line_report.LAYER_RANK[src]


# (importing layer, imported layer) -> (imports allowed, why). The list may only shrink: a fixed edge must go.
RANK_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_acp', 'rex_rt', 'ai_runtime_rex/core/acp/server.py'): (2, 'ACP server and the JSONL bridge drive the agent loop and Config directly (steps 7-9 put them behind Session)'),
    ('rex_acp', 'rex_rt', 'ai_runtime_rex/core/cli/jsonl_bridge.py'): (5, 'ACP server and the JSONL bridge drive the agent loop and Config directly (steps 7-9 put them behind Session)'),
    ('rex_cli', 'rex_tui', 'ai_runtime_rex/cli/launch.py'): (4, 'launch.py (the `rex` command) starts the TUI and shows its help text/sysinfo (step 10-11b: launcher stays, TUI behind a function)'),
    ('rex_cli', 'rex_web', 'ai_runtime_rex/cli/launch.py'): (1, 'launch.py starts the web front-end in-process (step 11b: start it as a child)'),
    ('rex_rt', 'rex_cli', 'ai_runtime_rex/core/__init__.py'): (1, 'core/__init__ imports the REPL package; mcp_tool imports mcp.cliconfig (step 12 cuts both)'),
    ('rex_rt', 'rex_cli', 'ai_runtime_rex/core/tools/mcp_tool.py'): (1, 'core/__init__ imports the REPL package; mcp_tool imports mcp.cliconfig (step 12 cuts both)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/guard/__init__.py'): (3, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/guard/copyclient.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/guard/engine.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/guard/sandbox.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/permissions/__init__.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/permissions/own_paths.py'): (2, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/permissions/skip.py'): (3, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/permissions/store.py'): (2, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/__init__.py'): (2, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/bash.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/edit.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/fileops.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/git.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/actions.py'): (2, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/app.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/chat.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/helptext.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/main.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/sysinfo.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_web', 'rex_cli', 'ai_runtime_rex/web/config.py'): (1, 'web config/rexproc import cli.paths (install paths; step 10 moves them to rex_appkit)'),
    ('rex_web', 'rex_cli', 'ai_runtime_rex/web/rexproc.py'): (1, 'web config/rexproc import cli.paths (install paths; step 10 moves them to rex_appkit)'),
}
RANK_ALLOWED_TOTAL = 43  # frozen sum of the counts above: lower it when an entry shrinks, never raise it


def _rank_violations() -> dict[tuple[str, str, str], list[str]]:
    return {e: v for e, v in layer_edges().items() if goes_up(e[0], e[1])}


def test_no_import_goes_up_a_rank():
    problems = [f"{e}: {len(v)} found, {RANK_ALLOWED.get(e, (0,))[0]} allowed: {v[:3]}"
                for e, v in sorted(_rank_violations().items()) if len(v) > RANK_ALLOWED.get(e, (0,))[0]]
    assert not problems, "imports that go up (or sideways) in the layer ranks:\n" + "\n".join(problems)


def test_rank_allow_list_has_no_stale_entries():
    found = _rank_violations()
    stale = [f"{e}: allows {n}, found {len(found.get(e, []))}" for e, (n, _) in RANK_ALLOWED.items()
             if len(found.get(e, [])) < n]
    assert not stale, "edge fixed: lower or delete these RANK_ALLOWED entries:\n" + "\n".join(stale)


# Stdlib rule: production code imports the standard library, first-party packages and declared dependencies only.
FIRST_PARTY_ROOTS = {"ai_runtime_rex", "runtime", "lib_runtime_rex", "rexlib"}
# Declared in pyproject.toml (dependencies): third-party root -> layers that may use it.
DECLARED_DEPS = {"kikolib": {"rex_rt", "rex_extras", "rex_appkit", "rex_cli", "rex_tui", "rex_web"},  # until step 13
                 "py_vision_free": {"rex_tui"}}
# (layer, third-party root) -> (imports allowed, why): optional or soon-to-go uses. May only shrink.
THIRD_PARTY_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_appkit', 'inventory', 'ai_runtime_rex/appkit/sysinfo.py'): (3, 'vendored `inventory` package, loaded by name with importlib (vendor/ is put on sys.path at run time); stays a third-party name for the scan so any other file using it fails'),
    ('rex_cli', 'pyreadline3', 'ai_runtime_rex/core/cli/readline.py'): (1, 'optional Windows readline, imported in a try block'),
    ('rex_tools', 'kikolib', 'ai_runtime_rex/core/tools/engines/base.py'): (1, 'web fetch/search use kikolib.http (step 6/13: pass an http function in)'),
    ('rex_tools', 'kikolib', 'ai_runtime_rex/core/tools/webfetch.py'): (1, 'web fetch/search use kikolib.http (step 6/13: pass an http function in)'),
    ('rex_tools', 'redis', 'ai_runtime_rex/core/guard/sandbox.py'): (1, 'guard sandbox talks to Redis in a lazy import, only in the container (step 6)'),
}
THIRD_PARTY_ALLOWED_TOTAL = 7  # frozen sum of the counts above: lower it when an entry shrinks, never raise it


def third_party_imports() -> dict[tuple[str, str, str], list[str]]:
    found: dict[tuple[str, str, str], list[str]] = {}
    for rel, path in line_report.production_files(ROOT):
        layer = line_report.layer_of(rel) or "?"
        for mod, line in _import_targets(path):
            top = mod.split(".")[0]
            if top and top not in sys.stdlib_module_names and top not in FIRST_PARTY_ROOTS:
                if layer not in DECLARED_DEPS.get(top, ()):
                    found.setdefault((layer, top, rel), []).append(f"{rel}:{line} -> {mod}")
    return found


def test_production_imports_only_stdlib_first_party_and_declared_dependencies():
    found = third_party_imports()
    problems = [f"{k}: {len(v)} found, {THIRD_PARTY_ALLOWED.get(k, (0,))[0]} allowed: {v[:3]}"
                for k, v in sorted(found.items()) if len(v) > THIRD_PARTY_ALLOWED.get(k, (0,))[0]]
    stale = [f"{k}: allows {n}, found {len(found.get(k, []))}" for k, (n, _) in THIRD_PARTY_ALLOWED.items()
             if len(found.get(k, [])) < n]
    assert not problems, "third-party imports:\n" + "\n".join(problems)
    assert not stale, "import fixed: lower or delete THIRD_PARTY_ALLOWED entries:\n" + "\n".join(stale)


# Front-end rule (lenient now, strict at step 11b): a front-end reaches the engine only through its public surface.
FRONT_ENDS = {"rex_cli", "rex_tui", "rex_web", "rex_gui"}
ENGINE_LAYERS = {"rex_mcp", "rex_acp", "rex_tools", "rex_rt", "rex_extras"}
PUBLIC_SURFACE = ("ai_runtime_rex", "ai_runtime_rex.api", "ai_runtime_rex.runtime.embed")  # facades of rex_rt
PUBLIC_PACKAGES = ("lib_runtime_rex",)  # the lib-rex facade, with its submodules
# (front-end layer, engine module) -> (imports allowed, why). May only shrink; rex_tui, rex_web and rex_gui take none.
FRONT_END_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_cli', 'ai_runtime_rex.core', 'ai_runtime_rex/rt/__init__.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/__main__.py'): (2, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/cli_args.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/commands.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/repl_commands.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/setup.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.acp', 'runtime/__main__.py'): (2, 'ACP server start for `--acp`; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'ai_runtime_rex/rt/parts.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/__main__.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/cli_args.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/commands.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/oneshot.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/repl_commands.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/setup.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'ai_runtime_rex/core/cli/__init__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'ai_runtime_rex/rt/__main__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'runtime/__main__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'ai_runtime_rex/rt/parts.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'runtime/__main__.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'runtime/repl_commands.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'ai_runtime_rex/core/cli/render.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/__main__.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/commands.py'): (2, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/setup.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.hooks', 'runtime/__main__.py'): (1, 'REPL hook listing; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/oneshot.py'): (1, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/repl_commands.py'): (3, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/repl_helpers.py'): (1, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'ai_runtime_rex/rt/__main__.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'ai_runtime_rex/rt/parts.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/__main__.py'): (2, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/cli_args.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/repl_commands.py'): (4, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/setup.py'): (4, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.profiles', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'profile CLI sub-command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.session', 'runtime/commands.py'): (1, 'session store for --continue; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.session', 'runtime/oneshot.py'): (1, 'session store for --continue; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.skills', 'ai_runtime_rex/core/skills/cli.py'): (1, 'skills CLI sub-command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/core/cli/shell.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/rt/parts.py'): (3, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/runtime/shellsetup.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'runtime/commands.py'): (5, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'runtime/repl_commands.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.trust', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'folder trust prompt; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.extras.orchestrator', 'runtime/commands.py'): (1, 'REPL orchestrator command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.envconfig', 'runtime/setup.py'): (1, 'AI_REX_* env parsing; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.providers', 'runtime/repl_commands.py'): (1, 'backend choice; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'ai_runtime_rex/runtime/shellsetup.py'): (2, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'runtime/cli_args.py'): (1, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'runtime/setup.py'): (2, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
}
FRONT_END_ALLOWED_TOTAL = 77  # frozen sum of the counts above: lower it when an entry shrinks, never raise it


def front_end_reach() -> dict[tuple[str, str, str], list[str]]:
    found: dict[tuple[str, str, str], list[str]] = {}
    for rel, path in line_report.production_files(ROOT):
        if line_report.layer_of(rel) not in FRONT_ENDS:
            continue
        for mod, line in _import_targets(path):
            target = _file_of(mod)
            if not target or line_report.layer_of(target) not in ENGINE_LAYERS or _under(mod, *PUBLIC_PACKAGES):
                continue
            dotted = target.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            if dotted in PUBLIC_SURFACE:
                continue
            key = (line_report.layer_of(rel), ".".join(dotted.split(".")[:3]), rel)
            found.setdefault(key, []).append(f"{rel}:{line} -> {mod}")
    return found


def test_front_ends_reach_into_the_engine_only_as_listed():
    found = front_end_reach()
    problems = [f"{k}: {len(v)} found, {FRONT_END_ALLOWED.get(k, (0,))[0]} allowed: {v[:3]}"
                for k, v in sorted(found.items()) if len(v) > FRONT_END_ALLOWED.get(k, (0,))[0]]
    stale = [f"{k}: allows {n}, found {len(found.get(k, []))}" for k, (n, _) in FRONT_END_ALLOWED.items()
             if len(found.get(k, [])) < n]
    assert not problems, "front-end imports of engine internals:\n" + "\n".join(problems)
    assert not stale, "import fixed: lower or delete FRONT_END_ALLOWED entries:\n" + "\n".join(stale)
    assert not {k for k in FRONT_END_ALLOWED if k[0] != "rex_cli"}, "only rex_cli may be allow-listed"


def test_every_production_file_maps_to_a_layer():
    unmapped = [rel for rel, _ in line_report.production_files(ROOT) if line_report.layer_of(rel) is None]
    assert not unmapped, "add these files to PREFIX_LAYER in tools/line_report.py:\n" + "\n".join(unmapped)


def _plant_tree(root: Path) -> None:
    """A tiny repo: the four production roots, a target module, and three offenders inside rex_tools."""
    for top in line_report.PRODUCTION_ROOTS:
        (root / top).mkdir(parents=True, exist_ok=True)
    tools = root / "ai_runtime_rex" / "core" / "tools"
    (root / "ai_runtime_rex" / "core" / "agent").mkdir(parents=True)
    tools.mkdir(parents=True)
    (root / "ai_runtime_rex" / "core" / "agent" / "loop.py").write_text("X = 1\n")
    (tools / "up.py").write_text("def f():\n    from ai_runtime_rex.core.agent import loop\n")
    (tools / "stringy.py").write_text("import importlib\nimportlib.import_module('ai_runtime_rex.core.agent.loop')\n"
                                      "__import__('ai_runtime_rex.core.agent.loop')\n")
    (tools / "third.py").write_text("def f():\n    import requests\n    importlib.import_module('inventory.x')\n")


def test_scanners_catch_planted_violations_end_to_end(tmp_path, monkeypatch):
    """An upward import, string imports and third-party imports in a temp tree are found by the real scanners."""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)  # _imports and _file_of work relative to ROOT
    _plant_tree(tmp_path)
    base = "ai_runtime_rex/core/tools/"
    edges = _rank_violations()
    assert len(edges[("rex_tools", "rex_rt", base + "up.py")]) == 1
    assert len(edges[("rex_tools", "rex_rt", base + "stringy.py")]) == 2  # import_module and __import__ literals
    assert not set(edges) - {("rex_tools", "rex_rt", base + "up.py"), ("rex_tools", "rex_rt", base + "stringy.py")}
    assert all(k not in RANK_ALLOWED for k in edges)  # so the real test would fail on every one of them
    third = third_party_imports()
    assert {k: len(v) for k, v in third.items()} == {("rex_tools", "requests", base + "third.py"): 1,
                                                     ("rex_tools", "inventory", base + "third.py"): 1}
    assert all(k not in THIRD_PARTY_ALLOWED for k in third)


def test_string_import_scan_ignores_computed_names(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    mod = tmp_path / "m.py"
    mod.write_text("import importlib\nname = 'x'\nimportlib.import_module(name)\n__import__(name)\nimport_module('a.b')\n")
    assert list(_imports(mod)) == [("importlib", 1), ("a.b", 5)]


def test_rank_helpers_know_the_order():
    assert goes_up("rex_tools", "rex_rt") and goes_up("rex_mcp", "rex_tools") and not goes_up("rex_rt", "rexlib")
    assert goes_up("rexlib", "rex_mcp") and not goes_up("rex_appkit", "rex_rt") and goes_up("rex_tui", "rex_web")
