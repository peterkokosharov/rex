# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Step 7l: rex never runs as root / Administrator; no flag, variable or config key lifts it."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rexlib import privilege

ROOT = Path(__file__).resolve().parent.parent
real = pytest.mark.real_privilege


def _real_module():
    """A fresh copy of rexlib.privilege loaded from its file: the test harness (an installed .pth, tests/_unelevated)
    patches only the module imported by name, so this copy always has the REAL ``is_elevated``."""
    spec = importlib.util.spec_from_file_location("rexlib_privilege_real", privilege.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _really_elevated(mod) -> bool:
    return (os.geteuid() == 0 or os.getuid() == 0) if os.name != "nt" else mod._windows_elevated()


@real
def test_posix_root_is_elevated(monkeypatch):
    real_priv = _real_module()
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    assert real_priv.is_elevated()
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getuid", lambda: 0, raising=False)
    assert real_priv.is_elevated()  # a real uid 0 counts too


@real
def test_posix_normal_user_is_not_elevated(monkeypatch):
    real_priv = _real_module()
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    assert not real_priv.is_elevated()


@real
def test_windows_follows_the_token_and_fails_closed(monkeypatch):
    real_priv = _real_module()
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(real_priv, "_windows_elevated", lambda: False)
    assert not real_priv.is_elevated()
    monkeypatch.setattr(real_priv, "_windows_elevated", lambda: True)
    assert real_priv.is_elevated()


@real
def test_windows_ctypes_failure_counts_as_elevated(monkeypatch):
    real_priv = _real_module()
    monkeypatch.setitem(sys.modules, "ctypes", None)  # import ctypes raises ImportError
    assert real_priv._windows_elevated() is True


def test_refuse_exits_5_with_the_message(monkeypatch, capsys):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    with pytest.raises(SystemExit) as stop:
        privilege.refuse_if_elevated()
    assert stop.value.code == 5
    assert "refuses to run as root/Administrator" in capsys.readouterr().err
    with pytest.raises(PermissionError):
        privilege.refuse_spawn()


def test_not_elevated_passes(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: False)
    privilege.refuse_if_elevated()
    privilege.refuse_spawn()


def test_tool_children_are_not_started_when_elevated(monkeypatch, tmp_path):
    from rex_tools.bash import run_tree
    from rex_tools.git import _run_local_git
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    with pytest.raises(PermissionError):
        run_tree([sys.executable, "-c", "print(1)"], cwd=tmp_path, env=None, timeout=5)
    result = _run_local_git("status", ["git", "status"], tmp_path)
    assert result["exit_code"] == 1 and "root/Administrator" in result["stderr"]


def test_no_override_exists_in_production_code():
    import re
    pattern = re.compile(r"(?i:allow.?root|allow.?admin)|REX_[A-Z_]*(?:ADMIN|ELEVAT|AS_ROOT|ROOT_OK|RUN_AS)")
    hits = []
    for top in ("ai_runtime_rex", "runtime", "guard", "rex_tools/rex_tools", "rexlib/rexlib", "scripts"):
        for path in (ROOT / top).rglob("*.py"):
            if "tests" in path.parts or "build" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            hits += [f"{path.relative_to(ROOT)}: {m.group(0)}" for m in pattern.finditer(text)]
    assert not hits, hits


@real
def test_privilege_live():
    """Starts rex WITHOUT the test harness: elevated runner -> exit 5 + message (live proof on windows-latest),
    anywhere else it runs."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(ROOT)
    env["REX_HARNESS_REAL_PRIVILEGE"] = "1"  # read only by tests/_unelevated/rex_unelevated.py (site-packages install)
    done = subprocess.run([sys.executable, "-P", "-m", "runtime", "--version"], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    if _really_elevated(_real_module()):
        assert done.returncode == 5 and "refuses to run as root/Administrator" in done.stderr
    else:
        assert done.returncode == 0, done.stderr
