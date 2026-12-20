#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Rule G2, weak-test part: test shapes that pass whatever the product does. KIT-OWNED.

What and why: red-team 6 (2026-12-05) kept a wrong product GREEN with tests that cannot fail: an assertion inside
a context manager whose __exit__ returns True, try/except AssertionError, monkeypatching the very function the
test asserts on, KIT_COVERS naming a trivial helper while the assertion calls the real function. The mutation gate
(mutants.py) catches what a mutant can show; these shapes are refused statically in every test file:
  W1 `__exit__` / `__aexit__` returns something other than None/False (it would swallow the AssertionError).
  W2 a bare `except:` or an `except` that catches AssertionError, Exception or BaseException.
  W3 pytest.raises only as a `with` item, never for AssertionError/Exception/BaseException; its `as` name only as
     .value / .type / .match(...) / .typename (no traceback, frames or locals).
  W4 monkeypatch.setattr/delattr never on a name in KIT_COVERS, nor on a name the file also calls (asserting on a
     patched function proves nothing).
  W5 every KIT_COVERS function is called somewhere in the file (a covered function that is never called is RED).
  W6 a product function called inside an `assert` is named in KIT_COVERS (so its mutants must be killed too).
  W7 (red-team 7: the product was wrong in an uncovered helper and the test patched the helper) monkeypatch never
     replaces product logic: setattr/delattr on a product module only for a name that module imports from outside
     the repo (`time`, `socket`, ...), never one it defines or takes from another product module; setattr/delattr/
     setitem/delitem never on a product class, function or object (`calc.Klass`, `calc.TABLE`, a from-imported
     product name); the patched name is a constant. Chosen over mutating patched functions (they are replaced in
     the test, so every mutant would survive: the same verdict, slower and less clear). Not decidable here: a patch
     on an instance the test got from product code (`monkeypatch.setattr(client, "send", ...)`) - reviewer.
Reviewer-only (not decidable by a scan): a product that is a lookup table of exactly the tested example values,
and assertions that are true for many wrong results in ways a mutant does not show.
Standard library only; check_allow.py imports it.
"""
import ast
from pathlib import Path

CATCH_ALL = {"AssertionError", "Exception", "BaseException"}
EXCINFO_OK = {"value", "type", "match", "typename"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _names(node: ast.AST | None) -> set[str]:
    if node is None:
        return set()
    elts = node.elts if isinstance(node, ast.Tuple) else [node]
    return {_dotted(e).rsplit(".", 1)[-1] for e in elts}


def _called(tree: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                out.add(n.func.id)
            elif isinstance(n.func, ast.Attribute):
                out.add(n.func.attr)
    return out


def _w1_w2(n: ast.AST) -> str:
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ("__exit__", "__aexit__"):
        for r in ast.walk(n):
            if isinstance(r, ast.Return) and r.value is not None and not (
                    isinstance(r.value, ast.Constant) and r.value.value in (None, False)):
                return f"{n.name} returns a value (would swallow a failing assertion)"
    if isinstance(n, ast.ExceptHandler):
        hit = _names(n.type) & CATCH_ALL
        if n.type is None or hit:
            return f"except {sorted(hit)[0] if hit else '(bare)'} (would swallow a failing assertion)"
    return ""


def _w3(tree: ast.AST) -> list[tuple[int, str]]:
    out, with_items, excinfo = [], set(), set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items:
                if _dotted(getattr(it.context_expr, "func", it.context_expr)) == "pytest.raises":
                    with_items.add(id(it.context_expr))
                    if isinstance(it.optional_vars, ast.Name):
                        excinfo.add(it.optional_vars.id)
    parents = {id(c): p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _dotted(n.func) == "pytest.raises":
            if id(n) not in with_items:
                out.append((n.lineno, "pytest.raises other than as a `with` item"))
            hit = _names(n.args[0] if n.args else None) & CATCH_ALL
            if hit:
                out.append((n.lineno, f"pytest.raises({sorted(hit)[0]}) (catches a failing assertion)"))
        elif isinstance(n, ast.Name) and n.id in excinfo and isinstance(n.ctx, ast.Load):
            p = parents.get(id(n))
            if not (isinstance(p, ast.Attribute) and p.attr in EXCINFO_OK):
                out.append((n.lineno, f"pytest.raises result {n.id} used other than as "
                                      f"{n.id}.value/.type/.match/.typename"))
    return out


def _w4_w5(tree: ast.AST, covers: list[str]) -> list[tuple[int, str]]:
    out, called = [], _called(tree)
    quals = [c.split("::", 1)[1] for c in covers]
    targets = {q.split(".")[0] for q in quals} | {q.rsplit(".", 1)[-1] for q in quals}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _dotted(n.func) in ("monkeypatch.setattr", "monkeypatch.delattr") and \
                len(n.args) >= 2 and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str):
            name = n.args[1].value
            if name in targets:
                out.append((n.lineno, f"monkeypatch replaces {name}, which KIT_COVERS names"))
            elif name in called:
                out.append((n.lineno, f"monkeypatch replaces {name} and the file calls {name} (asserts on a patch)"))
    for c in covers:
        last = c.split("::", 1)[1].rsplit(".", 1)[-1]
        if last not in called:
            out.append((0, f"KIT_COVERS names {c}, but the file never calls {last}"))
    return out


def _product_defs(tree: ast.AST, root: Path, is_product) -> dict[str, str]:
    """Name bound in the test -> 'path.py::func' for top-level functions imported from product modules."""
    out = {}
    for n in ast.walk(tree):
        if not isinstance(n, ast.ImportFrom) or n.level or not n.module or not is_product(n.module):
            continue
        base = root.joinpath(*n.module.split("."))
        src = next((p for p in (base.with_suffix(".py"), base / "__init__.py") if p.is_file()), None)
        if src is None:
            continue
        try:
            defs = {d.name for d in ast.parse(src.read_text(encoding="utf-8")).body
                    if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef))}
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        rel = src.resolve().relative_to(root.resolve()).as_posix()
        out.update({a.asname or a.name: f"{rel}::{a.name}" for a in n.names if a.name in defs})
    return out


def _w6(tree: ast.AST, covers: list[str], root: Path, is_product) -> list[tuple[int, str]]:
    defs, out, seen = _product_defs(tree, root, is_product), [], set()
    for a in (n for n in ast.walk(tree) if isinstance(n, ast.Assert)):
        for c in ast.walk(a.test):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in defs:
                want = defs[c.func.id]
                if want not in covers and want not in seen:
                    seen.add(want)
                    out.append((a.lineno, f"the assert calls {want}, which KIT_COVERS does not name"))
    return out


MONKEY_ALL = {"monkeypatch.setattr", "monkeypatch.delattr", "monkeypatch.setitem", "monkeypatch.delitem"}


def _source(root: Path, mod: str) -> Path | None:
    base = root.joinpath(*mod.split("."))
    return next((p for p in (base.with_suffix(".py"), base / "__init__.py") if p.is_file()), None)


def _own_names(src: Path, is_product) -> set[str]:
    """Top-level names a product module defines itself or imports from another product module."""
    try:
        tree = ast.parse(src.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return set()
    out: set[str] = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                out |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
        elif isinstance(n, ast.ImportFrom) and (n.level or is_product(n.module or "")):
            out |= {a.asname or a.name for a in n.names}
        elif isinstance(n, ast.Import):
            out |= {a.asname or a.name.split(".")[0] for a in n.names if is_product(a.name)}
    return out


def _bindings(tree: ast.AST, root: Path, is_product) -> tuple[dict[str, str], set[str]]:
    """Test-file names bound to product modules (name -> dotted module) and to other product objects."""
    mods: dict[str, str] = {}
    objs: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if is_product(a.name):
                    top = a.name.split(".")[0]
                    mods[a.asname or top] = a.name if a.asname else top
        elif isinstance(n, ast.ImportFrom) and not n.level and n.module and is_product(n.module):
            for a in n.names:
                full = f"{n.module}.{a.name}"
                if _source(root, full):
                    mods[a.asname or a.name] = full
                else:
                    objs.add(a.asname or a.name)
    return mods, objs


def _w7_target(node: ast.AST, mods, objs, root: Path) -> tuple[Path | None, str]:
    """(module source, '') if the target is a product module; (None, why) if it is product logic; (None, '')."""
    parts = _dotted(node).split(".") if _dotted(node) else []
    if not parts:
        return None, ""
    if parts[0] in objs:
        return None, f"{parts[0]} is a product object"
    if parts[0] not in mods:
        return None, ""
    full = [*mods[parts[0]].split("."), *parts[1:]]
    for i in range(len(full), 0, -1):
        src = _source(root, ".".join(full[:i]))
        if src is not None:
            return (src, "") if i == len(full) else (None, f"{'.'.join(parts)} is product code, not a module")
    return None, ""


def _w7(tree: ast.AST, root: Path, is_product) -> list[tuple[int, str]]:
    mods, objs = _bindings(tree, root, is_product)
    out = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and _dotted(n.func) in MONKEY_ALL and n.args):
            continue
        src, why = _w7_target(n.args[0], mods, objs, root)
        if why:
            out.append((n.lineno, f"monkeypatch on {why} (a test may not replace product logic, W7)"))
        elif src is not None and _dotted(n.func).endswith(("setattr", "delattr")):
            name = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else None
            if not isinstance(name, str):
                out.append((n.lineno, "monkeypatch of a product module with a computed name (W7)"))
            elif name in _own_names(src, is_product):
                rel = src.resolve().relative_to(root.resolve()).as_posix()
                out.append((n.lineno, f"monkeypatch replaces {name}, which {rel} defines (product logic; patch "
                                      f"only what the product imports from outside the repo, W7)"))
    return out


def problems(tree: ast.Module, covers: list[str] | None, root: Path, is_product) -> list[tuple[int, str]]:
    """(line, what) of every W1-W6 finding of a parsed test file (covers None: W4-W6 are skipped)."""
    out = [(getattr(n, "lineno", 0), w) for n in ast.walk(tree) if (w := _w1_w2(n))]
    out += _w3(tree) + _w7(tree, root, is_product)
    if covers:
        out += _w4_w5(tree, covers) + _w6(tree, covers, root, is_product)
    return sorted(out)
