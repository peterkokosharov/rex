# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Cleanup plan step 12: package seams with deprecation shims, one version source (1b: the three top-level alias packages are gone).

Every old import path resolves to the identical object at its new home, warns once (``DeprecationWarning``), our
own code paths import no old path, all version readers agree with ``ai_runtime_rex.__version__``, and the wheel's
package list contains ``ai_runtime_rex.extras``.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# old module path -> new module path
MODULE_ALIASES = {
    "ai_runtime_rex.core.rex": "ai_runtime_rex.extras.rex",
    "ai_runtime_rex.core.permissions.policy": "ai_runtime_rex.extras.permissions.policy",
    "ai_runtime_rex.core.permissions.executor": "ai_runtime_rex.extras.permissions.executor",
}

# (old package, name) -> new module
NAME_ALIASES = {
    **{("ai_runtime_rex.core", n): "ai_runtime_rex.extras.rex"
       for n in ("REX", "AgentRole", "AgentContext", "AgentResult", "SubagentHandle", "Subscription")},
    ("ai_runtime_rex.core.permissions", "DefaultPermissionPolicy"): "ai_runtime_rex.extras.permissions.policy",
    ("ai_runtime_rex.core.permissions", "PermissionCheckingExecutor"): "ai_runtime_rex.extras.permissions.executor",
    ("ai_runtime_rex.core.permissions", "create_permission_executor"): "ai_runtime_rex.extras.permissions.executor",
}


def _run(code: str, *flags: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, *flags, "-c", code], cwd=str(ROOT), env=env, capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL)


@pytest.mark.parametrize(("old", "new"), sorted(MODULE_ALIASES.items()))
def test_old_module_path_is_the_same_object(old, new):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        alias = importlib.import_module(old)
    real = importlib.import_module(new)
    assert alias is real
    assert real.__spec__.name == new


@pytest.mark.parametrize(("pkg", "name", "new"), sorted((p, n, m) for (p, n), m in NAME_ALIASES.items()))
def test_old_name_is_the_same_object(pkg, name, new):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        value = getattr(importlib.import_module(pkg), name)
    assert value is getattr(importlib.import_module(new), name)


def test_unknown_name_still_raises_attribute_error():
    import ai_runtime_rex.core as core
    import ai_runtime_rex.core.permissions as perms

    with pytest.raises(AttributeError):
        core.no_such_name  # noqa: B018
    with pytest.raises(AttributeError):
        perms.no_such_name  # noqa: B018


@pytest.mark.parametrize("old", ["ai_runtime_rex.core.rex", "ai_runtime_rex.core.permissions.policy"])
def test_old_path_warns_once_at_the_importer(old):
    code = ("import warnings; warnings.simplefilter('always')\n"
            "with warnings.catch_warnings(record=True) as w:\n"
            f"    import {old}\n    import {old}\n"
            "dep = [x for x in w if issubclass(x.category, DeprecationWarning) and 'deprecated' in str(x.message)]\n"
            "print(len(dep), dep[0].filename if dep else '-')\n")
    out = _run(code)
    assert out.returncode == 0, out.stderr
    count, filename = out.stdout.split()
    assert count == "1"
    assert filename == "<string>"


def test_old_name_warns_once():
    code = ("import warnings; warnings.simplefilter('always')\n"
            "import ai_runtime_rex.core as core\n"
            "with warnings.catch_warnings(record=True) as w:\n"
            "    core.REX; core.REX\n"
            "print(sum(issubclass(x.category, DeprecationWarning) for x in w))\n")
    out = _run(code)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "1"


def test_sandbox_manager_old_name_still_works():
    code = ("import warnings; warnings.simplefilter('always')\n"
            "import ai_runtime_rex.core\n"
            "with warnings.catch_warnings(record=True) as w:\n"
            "    from ai_runtime_rex.core.guard import SandboxManager as A\n"
            "    from ai_runtime_rex.core.guard import SandboxManager as B\n"
            "from ai_runtime_rex.extras.sandbox import SandboxManager as N\n"
            "print(A is N and B is N, sum(issubclass(x.category, DeprecationWarning) for x in w))\n")
    out = _run(code)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "True 1"


def test_own_code_paths_import_no_old_path():
    code = ("import sys, warnings\n"
            "warnings.filterwarnings('error', message='.*is deprecated; import ai_runtime_rex', "
            "category=DeprecationWarning)\n"
            "import runtime.__main__, runtime.commands, runtime.oneshot, runtime.repl_commands, runtime.setup\n"
            "import ai_runtime_rex.api, ai_runtime_rex.runtime.embed, ai_runtime_rex.core.acp.server\n"
            "import ai_runtime_rex.extras.orchestrator, ai_runtime_rex.extras.rex\n"
            "old = sorted(m for m in sys.modules if m.split('.')[0] in ('runtimelib', 'rex_runtime_lib', "
            "'orchestrator'))\n"
            "print(old)\n")
    out = _run(code)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_engine_import_loads_no_extras():
    out = _run("import sys, ai_runtime_rex.core, ai_runtime_rex.api\n"
               "print(sorted(m for m in sys.modules if m.startswith('ai_runtime_rex.extras')))")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_versions_agree():
    import ai_runtime_rex
    import ai_runtime_rex.core as core
    import ai_runtime_rex.extras.orchestrator as orch

    ver = ai_runtime_rex.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", ver)
    assert core.__version__ == orch.__version__ == ver
    app = (ROOT / "packaging" / "app.toml").read_text(encoding="utf-8")
    assert re.search(r'^version_file = "ai_runtime_rex/__init__.py"$', app, re.M)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = {attr = "ai_runtime_rex.__version__"}' in pyproject
    hardcoded = [p.relative_to(ROOT).as_posix() for d in ("ai_runtime_rex", "runtime")
                 for p in (ROOT / d).rglob("*.py")
                 if "__pycache__" not in p.parts and re.search(r"^__version__\s*=", p.read_text(encoding="utf-8"),
                                                               re.M)]
    assert hardcoded == ["ai_runtime_rex/__init__.py"]


def test_cli_version_is_the_source():
    import ai_runtime_rex

    out = _run("import sys; sys.argv = ['ai-rex', '--version']; import runtime.__main__ as m; m.main()")
    assert out.stdout.strip() == f"ai-rex {ai_runtime_rex.__version__}"


def test_wheel_package_list_contains_extras():
    import tomllib

    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    found = cfg["packages"]  # explicit list; tests/test_root_wheel.py builds the wheel from it
    for pkg in ("ai_runtime_rex.extras", "ai_runtime_rex.extras.orchestrator", "ai_runtime_rex.extras.permissions"):
        assert pkg in found
    assert "policy.yaml.example" in cfg["package-data"]["ai_runtime_rex.extras.orchestrator"]
    assert (ROOT / "ai_runtime_rex" / "extras" / "orchestrator" / "policy.yaml.example").is_file()


def test_old_top_level_alias_packages_are_gone():
    """Step 1b removed ``runtimelib``, ``orchestrator`` and ``rex_runtime_lib``; nothing may bring them back."""
    out = _run("import importlib.util as u\n"
               "print([n for n in ('runtimelib', 'orchestrator', 'rex_runtime_lib')"
               " if u.find_spec(n) is not None and u.find_spec(n).origin not in (None, 'namespace')])")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
    assert not [n for n in ("runtimelib", "orchestrator", "rex_runtime_lib") if any((ROOT / n).rglob("*.py"))]
