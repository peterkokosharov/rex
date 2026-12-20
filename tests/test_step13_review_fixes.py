# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Fixes from the independent review of cleanup steps 7-13: ``import *`` of core loads no extras, rex.config
``[agent] offer_tools``, and a bad agent setting is a clean ``ai-rex: ...`` usage error."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ai_runtime_rex.core.config import Config
from ai_runtime_rex.runtime import rexconfig

ROOT = Path(__file__).resolve().parent.parent
CFG = {"liteLLM": {"base_url": "http://x", "api_key": "k", "model": "m"}}


def test_star_import_of_core_loads_no_extras():
    code = (f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nfrom ai_runtime_rex.core import *\n"
            "bad = sorted(m for m in sys.modules if m.startswith('ai_runtime_rex.extras'))\n"
            "assert not bad, bad\nassert 'REX' not in globals()\n")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr


def test_deprecated_names_still_reachable_from_core():
    import ai_runtime_rex.core as core
    assert "REX" not in core.__all__
    assert core.REX is not None  # the DeprecationWarning is once per name per process, so not asserted here


def test_rex_config_offer_tools_is_read_and_checked(tmp_path):
    rc = rexconfig.parse("[agent]\noffer_tools = false\n", tmp_path / "rex.config")
    assert rc.agent["offer_tools"].value is False
    with pytest.raises(rexconfig.RexConfigError, match="offer_tools"):
        rexconfig.parse("[agent]\noffer_tools = maybe\n", tmp_path / "rex.config")


def test_rex_config_offer_tools_reaches_the_policy(tmp_path):
    from ai_runtime_rex.core.agent.policy import AgentPolicy
    from runtime.setup import apply_agent_policy

    sel = rexconfig.Selection(config=rexconfig.parse("[agent]\noffer_tools = false\n", tmp_path / "rex.config"))
    cfg = Config(dict(CFG))
    apply_agent_policy(cfg, sel)
    assert AgentPolicy.from_config(cfg).offer_tools is False
    cfg = Config({**CFG, "agent": {"offer_tools": "true"}})  # env wins over the file
    apply_agent_policy(cfg, sel)
    assert AgentPolicy.from_config(cfg).offer_tools is True


def test_bad_tool_choice_in_config_is_a_usage_error():
    from runtime.setup import UsageError, apply_agent_policy

    with pytest.raises(UsageError, match="tool_choice"):
        apply_agent_policy(Config({**CFG, "agent": {"tool_choice": "often"}}), rexconfig.Selection())
    with pytest.raises(UsageError, match="max_steps"):
        apply_agent_policy(Config({**CFG, "agent": {"max_steps": "many"}}), rexconfig.Selection())


def test_bad_tool_choice_from_env_prints_ai_rex_error_not_a_traceback(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_REX")}
    env.update({"AI_REX_AGENT__TOOL_CHOICE": "often", "AI_REX_BASE_URL": "http://127.0.0.1:9"})
    code = (f"import sys, runpy; sys.path.insert(0, {str(ROOT)!r}); sys.argv = ['runtime', '--show-config']\n"
            "runpy.run_module('runtime', run_name='__main__', alter_sys=True)")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert r.stderr.startswith("ai-rex: ") and "tool_choice" in r.stderr and "Traceback" not in r.stderr
