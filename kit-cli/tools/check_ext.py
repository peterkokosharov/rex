#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Rule G2, reach part for the installed packages on the test allowlist (plan K1b: py_vision_free). KIT-OWNED.

What and why: the text UI steps test against py_vision_free (`py_vision_free.testing` drives a headless terminal),
so those two modules join the test allowlist (check_allow.py TEST_EXTERNAL). A package that is not part of the rex
tree is a new road out of the allowlist: `py_vision_free.testing.os`, or a function it imported from `subprocess`,
would hand a test what `import os` may not. check_reach.py closes that road for the repo's own modules by reading
their sources; this file does the same for the external packages:
  1 the package folder is found ONCE through the dev venv python (env REX_PY, as gate.sh sets it):
    importlib.util.find_spec(top) - the package is located, never imported or run; not found = RED (fail closed);
  2 every attribute path a test reads from such a module is walked over the SOURCE of the package: a name the module
    bound by `import X` is the module X; a name bound by `from B import n` is the module B.n if that is a module,
    else an object of B; a submodule file is a module. A module off the test allowlist is RED; an object that came
    from a module off the allowlist and outside the package (`from subprocess import run`) is RED; a name the
    module defines itself is fine (its attributes are not walked, as for product modules).
Standard library only; check_reach.py imports it.
"""
import ast
import importlib.util
import os
import subprocess
from pathlib import Path

# top-level package -> the modules of it that test files may import (check_allow.py TEST_EXTERNAL)
EXTERNAL = {"py_vision_free": ("py_vision_free", "py_vision_free.testing")}
ALLOWED = frozenset(m for mods in EXTERNAL.values() for m in mods)
_DIRS: dict[str, Path | None] = {}      # top -> package folder (cache; the selftest sets it directly)
_FIND = ("import importlib.util as u, sys\ns = u.find_spec(sys.argv[1])\n"
         "print(s.submodule_search_locations[0] if s and s.submodule_search_locations else '')")


def is_external(mod: str) -> bool:
    return mod.split(".")[0] in EXTERNAL


def package_dir(top: str) -> Path | None:
    """The folder of an installed package, as the dev venv python finds it (not imported); None if not found."""
    if top not in _DIRS:
        found = None
        py = os.environ.get("REX_PY", "")
        if py:
            try:
                out = subprocess.run([py, "-I", "-c", _FIND, top], capture_output=True, text=True, timeout=60)
                p = out.stdout.strip()
                found = Path(p) if out.returncode == 0 and p and Path(p).is_dir() else None
            except (OSError, subprocess.SubprocessError):
                found = None
        _DIRS[top] = found
    return _DIRS[top]


def source(mod: str) -> Path | None:
    """The source file of an external module (package __init__.py or module .py), None if not found."""
    parts = mod.split(".")
    d = package_dir(parts[0])
    if d is None:
        return None
    base = d.joinpath(*parts[1:])
    for p in ([base.with_suffix(".py")] if len(parts) > 1 else []) + [base / "__init__.py"]:
        if p.is_file():
            return p
    return None


def _is_module(name: str, stdlib: frozenset[str]) -> bool:
    if is_external(name):
        return source(name) is not None
    if name.split(".")[0] in stdlib:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False
    return False


def bindings(mod: str, src: Path) -> dict[str, tuple[str, str]]:
    """name -> (target, origin) of every name the module binds by import: (module, "") or (origin.name, origin)."""
    tree = ast.parse(src.read_text(encoding="utf-8"))
    pkg = mod.split(".") if src.name == "__init__.py" else mod.split(".")[:-1]
    out: dict[str, tuple[str, str]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = (a.name if a.asname else a.name.split(".")[0], "")
        elif isinstance(n, ast.ImportFrom):
            base = ".".join((pkg[:len(pkg) - n.level + 1] if n.level else []) + ([n.module] if n.module else []))
            for a in n.names:
                out[a.asname or a.name] = (f"{base}.{a.name}", base)
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Name) and n.value.id in out:
            out.update({t.id: out[n.value.id] for t in n.targets if isinstance(t, ast.Name)})
    return out


def path_problem(mod: str, attrs: list[str], allowed, stdlib: frozenset[str], walk_stdlib) -> str:
    """R2 for an attribute path that starts at an external module ('' if fine). An object the package re-exports
    from one of its own modules is followed to where it is made. walk_stdlib(mod, attrs): check_reach's walk for
    the rest of a path that reaches an allowed stdlib module."""
    cur, todo, seen, shown = mod, list(attrs), set(), ".".join([mod, *attrs])
    while todo:
        a = todo[0]
        if (cur, a) in seen:
            return ""                                   # an import cycle: nothing new to find
        seen.add((cur, a))
        src = source(cur)
        if src is None:
            return (f"{shown}: the kit cannot read the source of {cur} (not found by the dev venv python REX_PY), "
                    f"so it cannot tell what it hands out")
        try:
            b = bindings(cur, src).get(a)
        except (SyntaxError, UnicodeDecodeError, OSError):
            return f"{shown}: the source of {cur} does not parse for the kit"
        target, origin = b if b else (f"{cur}.{a}", None)
        if b is None and source(target) is None:
            return ""                                   # defined by the module itself
        if origin == "" or _is_module(target, stdlib):
            if not allowed(target):
                return f"{shown} reaches the module {target} (not on the test allowlist)"
            todo.pop(0)
            if not is_external(target):
                return walk_stdlib(target, todo) if todo else ""
            cur = target
        elif is_external(origin):
            cur, todo[0] = origin, target.rsplit(".", 1)[1]
        elif allowed(origin):
            return ""
        else:
            return f"{shown} reaches {target}, taken from {origin} (not on the test allowlist)"
    return ""
