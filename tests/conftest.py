# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Isolate tests from the developer's own AGENTS.md files, config and environment.

Also puts the rexlib project folder on ``sys.path`` so ``import rexlib`` finds ``rexlib/rexlib`` in tests that
import rexlib before the engine (the checkout layout; the wheel, deb, zip and installer carry the package top
level, see tests/test_rexlib_import_layouts.py).
"""

import os
import sys
from pathlib import Path

import pytest

_REXLIB_PROJECT = str(Path(__file__).resolve().parent.parent / "rexlib")
# REXLIB_TEST_INSTALLED=1 (the rexlib-wheel CI job): test the installed rexlib, never the checkout copy
# (tests/test_rexlib_installed.py checks where it came from).
if os.environ.get("REXLIB_TEST_INSTALLED") != "1" and _REXLIB_PROJECT not in sys.path:
    sys.path.insert(0, _REXLIB_PROJECT)
# rex_mcp (the MCP client library) is laid out the same way: project folder rex_mcp/ holds the package rex_mcp/rex_mcp.
_REX_MCP_PROJECT = str(Path(__file__).resolve().parent.parent / "rex_mcp")
# REX_MCP_TEST_INSTALLED=1 (the rex-mcp wheel CI job): test the installed rex_mcp, never the checkout copy.
if os.environ.get("REX_MCP_TEST_INSTALLED") != "1" and _REX_MCP_PROJECT not in sys.path:
    sys.path.insert(0, _REX_MCP_PROJECT)
# rex_tools (permission rules, guard and the tools) is laid out the same way: project folder rex_tools/ holds rex_tools/rex_tools.
_REX_TOOLS_PROJECT = str(Path(__file__).resolve().parent.parent / "rex_tools")
# REX_TOOLS_TEST_INSTALLED=1 (the rex-tools wheel CI job): test the installed rex_tools, never the checkout copy.
if os.environ.get("REX_TOOLS_TEST_INSTALLED") != "1" and _REX_TOOLS_PROJECT not in sys.path:
    sys.path.insert(0, _REX_TOOLS_PROJECT)


# Step 7l: rex never runs as root / Administrator, and GitHub's windows-latest runner IS an elevated Administrator.
# Test harness only (tests are never shipped; the product has no flag, variable or config for this): in-process
# tests get ``is_elevated`` patched to False below, python children started by tests get tests/_unelevated on
# PYTHONPATH (its sitecustomize does the same). A test marked ``real_privilege`` sees the real answer.
_UNELEVATED = str(Path(__file__).resolve().parent / "_unelevated")
os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (_UNELEVATED, os.environ.get("PYTHONPATH", "")) if p)


@pytest.fixture(autouse=True)
def _not_elevated(request, monkeypatch):
    if "real_privilege" in request.keywords:
        return
    from rexlib import privilege
    monkeypatch.setattr(privilege, "is_elevated", lambda: False)


@pytest.fixture(autouse=True, scope="session")
def _kikolib_wheel_cached():
    """The checkout launchers run the system Python, which may lack kikolib: they import the pinned wheel cached
    in build/kikolib-wheel (ai_runtime_rex.core). Fetch it once (network only when it is not cached yet)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("kikolib_wheel", Path(__file__).resolve().parent.parent
                                                  / "scripts" / "kikolib_wheel.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.wheel_path()


@pytest.fixture(autouse=True)
def _fresh_bash_lists():
    """The shipped bash lists are cached per process and an "always" answer adds a head to them: start each test clean."""
    from rex_tools.permissions import cmd_lists
    cmd_lists.shipped.cache_clear()
    yield
    cmd_lists.shipped.cache_clear()


@pytest.fixture(autouse=True)
def _no_standing_instructions(monkeypatch, tmp_path):
    """Run from an empty cwd and home with no user config, no RUNTIME_*/AI_REX_* variables, no warning history."""
    home = tmp_path / "_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    for key in [k for k in os.environ if k.startswith(("RUNTIME_", "AI_REX_"))]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("AI_REX_NO_DISCOVER", "1")  # installers run by tests skip the final `rex auto` machine scan
    import ai_runtime_rex.core.config.config as cfg
    from ai_runtime_rex.core.agent import instructions
    monkeypatch.setattr(cfg, "DEFAULT_CONFIG_PATH", home / ".config" / "ai-rex" / "config.yaml")
    monkeypatch.setattr(cfg, "DEFAULT_ENV_PATH", home / ".config" / "ai-rex" / ".env")
    instructions._WARNED_MISSING.clear()
    from ai_runtime_rex.core.config import paths
    monkeypatch.setattr(paths, "_warned", set())
    monkeypatch.setattr(paths, "_quiet", False)
    cfg.reset_config()
    yield
    cfg.reset_config()


@pytest.fixture
def plain_guard(monkeypatch):
    """A GuardClient without a copy session: no engine, no volume. For tests of the transport and the run command."""
    from ai_runtime_rex.core.guard import GuardClient
    monkeypatch.setattr(GuardClient, "_prepare_copy", lambda self: None)
    monkeypatch.setattr(GuardClient, "_copy_run_args", lambda self: ["-v", "test-volume:/workspace:rw"])
