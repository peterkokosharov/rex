# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Production code lines per target package (the "lines before/after" report of the layering refactor).

Usage: python -I tools/line_report.py        (stdlib only)

Also the single place that maps today's files onto the target layers of the layering spec; tests/test_layering.py
(rank rules) and tests/test_app_budget.py (line budgets) import LAYER_RANK, layer_of() and production_files().
Code lines = non-blank lines that are not ``#`` comments (docstrings count), the same count as test_app_budget.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Target layers and ranks (x10 so that rex_appkit can sit at 3.5). A module may import a lower rank, its own
# layer, and nothing else; layers of the same rank never import each other.
LAYER_RANK = {
    "rexlib": 0,
    "rex_mcp": 10, "rex_acp": 10, "rex_tools": 10,
    "rex_rt": 20,
    "rex_extras": 30,
    "rex_appkit": 35,
    "rex_cli": 40, "rex_tui": 40, "rex_web": 40, "rex_gui": 40,
}

# Production roots. scripts/, guard/ (the container entrypoint), tools/, vendor/ and tests/ are not engine code.
PRODUCTION_ROOTS = ("ai_runtime_rex", "runtime", "lib_runtime_rex", "rexlib/rexlib", "rex_mcp/rex_mcp")
# Repo-relative path prefix -> layer; the longest matching prefix wins (spec section 3, "Mapping: today -> target").
PREFIX_LAYER = {
    "rexlib/rexlib/": "rexlib",
    "rex_mcp/rex_mcp/": "rex_mcp", "ai_runtime_rex/core/mcp/cliconfig.py": "rex_cli",  # core/mcp/__init__ = re-export, rex_rt
    "ai_runtime_rex/core/acp/": "rex_acp", "ai_runtime_rex/core/cli/jsonl_bridge.py": "rex_acp",
    "ai_runtime_rex/core/cli/jsonl_": "rex_rt",  # event shaping, session list
    "ai_runtime_rex/core/cli/": "rex_cli",
    "ai_runtime_rex/core/tools/": "rex_tools", "ai_runtime_rex/core/tools/mcp_tool.py": "rex_rt",
    "ai_runtime_rex/core/tools/skills.py": "rex_rt",
    "ai_runtime_rex/core/permissions/": "rex_tools", "ai_runtime_rex/core/guard/": "rex_tools",
    "ai_runtime_rex/core/native/": "rex_tools", "ai_runtime_rex/core/security/": "rex_tools",
    "ai_runtime_rex/core/skills/cli.py": "rex_cli", "ai_runtime_rex/core/profiles/cli.py": "rex_cli",
    "ai_runtime_rex/core/": "rex_rt",  # agent, hooks, skills, config, session, llm, logging, profiles, trust, ...
    "ai_runtime_rex/runtime/": "rex_rt", "ai_runtime_rex/runtime/shellsetup.py": "rex_cli",
    "ai_runtime_rex/api.py": "rex_rt", "ai_runtime_rex/__init__.py": "rex_rt", "ai_runtime_rex/_shim.py": "rex_rt",
    "lib_runtime_rex/": "rex_rt",
    "ai_runtime_rex/extras/": "rex_extras",
    "ai_runtime_rex/appkit/": "rex_appkit",
    "ai_runtime_rex/cli/": "rex_tui", "ai_runtime_rex/cli/launch.py": "rex_cli", "ai_runtime_rex/cli/paths.py": "rex_cli",
    "ai_runtime_rex/rt/": "rex_cli",
    "ai_runtime_rex/web/": "rex_web",
    "runtime/": "rex_cli",
}


# Compatibility copies of moved files (kept equal to the original by a test); counted once, at the original.
COPIES = {"ai_runtime_rex/core/procutil.py"}  # copy of rexlib/rexlib/proc.py, loaded by path by scripts/cgw/process.py


def layer_of(rel: str) -> str | None:
    """Layer of a repo-relative posix path, or None for files outside the production roots."""
    best = max((p for p in PREFIX_LAYER if rel.startswith(p)), key=len, default=None)
    return PREFIX_LAYER[best] if best else None


def code_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))


def production_files(root: Path = ROOT):
    """Yield (repo-relative posix path, absolute Path) of every production .py file."""
    for top in PRODUCTION_ROOTS:
        if not (root / top).is_dir():  # a renamed or moved root must not silently shrink the report and the budgets
            raise FileNotFoundError(f"production root {top!r} is missing under {root} (fix PRODUCTION_ROOTS)")
        for path in sorted((root / top).rglob("*.py")):
            if "__pycache__" not in path.parts and path.relative_to(root).as_posix() not in COPIES:
                yield path.relative_to(root).as_posix(), path


def lines_per_layer(root: Path = ROOT) -> dict[str, int]:
    out: dict[str, int] = {}
    for rel, path in production_files(root):
        layer = layer_of(rel) or "UNMAPPED"
        out[layer] = out.get(layer, 0) + code_lines(path.read_text(encoding="utf-8"))
    return out


def report(root: Path = ROOT) -> str:
    counts = lines_per_layer(root)
    names = [*LAYER_RANK, *(n for n in counts if n not in LAYER_RANK)]
    rows = [f"{name:<12}{LAYER_RANK.get(name, '-')!s:>5}{counts.get(name, 0):>9}" for name in names]
    return "\n".join([f"{'package':<12}{'rank':>5}{'lines':>9}", *rows, f"{'TOTAL':<12}{'':>5}{sum(counts.values()):>9}"])


if __name__ == "__main__":
    print(report())
    sys.exit(0)
