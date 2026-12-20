# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Cleanup plan step 13: orchestration as its own layer.

The default single agent is pinned in ``test_step13_characterisation.py``. This file covers the new seams:
``AgentPolicy`` and ``LoopOptions`` into the loop, the ``task`` tool living only in the orchestrator (old paths are aliases), the
orchestrator turning a role policy into the sub-agent's ``AgentPolicy``, and rex.config ``[agent]``.
Fakes only; no network, no git, no subprocess (except one isolated interpreter for the import check).
"""

from __future__ import annotations

import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from ai_runtime_rex.core.agent.loop import AgentLoop
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm.client import ChatCompletionChunk

ROOT = Path(__file__).resolve().parent.parent
CFG = {"liteLLM": {"base_url": "http://x", "api_key": "k", "model": "m"}}


class Hooks:
    def __init__(self) -> None:
        self.events: list = []

    def trigger(self, event, **kw):
        self.events.append((event, kw))
        return []


class Session:
    session_id = "s"

    def append(self, *a, **k):
        pass


class Script:
    """Scripted LLM: each call pops one reply (a list of chunks); records the keyword arguments."""
    default_model = "m"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat_completion(self, **kw):
        self.calls.append(kw)
        return iter(self.replies.pop(0))


def _text(t):
    return ChatCompletionChunk(choices=[{"delta": {"content": t}, "finish_reason": "stop"}])


def _call(cid):
    return ChatCompletionChunk(choices=[{"delta": {"tool_calls": [{"index": 0, "id": cid, "type": "function",
                                         "function": {"name": "nope", "arguments": "{}"}}]},
                                         "finish_reason": "tool_calls"}])


def make_loop(data=None, llm=None, **kw):
    kw.setdefault("tool_names", ["fileops"])
    return AgentLoop(Config(dict(data or CFG)), llm_client=llm or object(), session_manager=Session(),
                     hook_engine=Hooks(), install_signal_handler=False, quiet=True, **kw)


# --- part 2: AgentPolicy and LoopOptions -----------------------------------------------------------------

def test_policy_value_and_from_config():
    from ai_runtime_rex.core.agent.policy import AgentPolicy

    assert AgentPolicy() == AgentPolicy(max_steps=60, offer_tools=True, tool_choice="auto", tool_names=None)
    cfg = Config({**CFG, "agent": {"max_steps": "12", "tool_choice": "Required", "offer_tools": "false"}})
    assert AgentPolicy.from_config(cfg) == AgentPolicy(max_steps=12, offer_tools=False, tool_choice="required")
    assert AgentPolicy.from_config(Config(dict(CFG))) == AgentPolicy()
    with pytest.raises(ValueError):
        AgentPolicy(tool_choice="sometimes")
    with pytest.raises(ValueError):
        AgentPolicy(max_steps=0)
    assert AgentPolicy(tool_names=["a", "b"]).tool_names == ("a", "b")


def test_policy_passed_in_wins_over_config():
    from ai_runtime_rex.core.agent.policy import AgentPolicy

    loop = make_loop({**CFG, "agent": {"max_steps": 7}}, policy=AgentPolicy(max_steps=3))
    assert loop.state.max_steps == 3 and loop.policy.max_steps == 3


def test_tool_names_keyword_becomes_the_policy_allowlist():
    from ai_runtime_rex.core.agent.policy import AgentPolicy

    loop = make_loop(tool_names=["fileops", "git"])
    assert loop.policy.tool_names == ("fileops", "git")
    assert sorted(loop.tools) == ["fileops", "git"]
    loop = make_loop(policy=AgentPolicy(tool_names=("bash",)), tool_names=None)
    assert sorted(loop.tools) == ["bash"]


def test_policy_without_tool_offering_sends_a_plain_chat_turn():
    from ai_runtime_rex.core.agent.policy import AgentPolicy

    llm = Script([[_text("hi")]])
    loop = make_loop(llm=llm, policy=AgentPolicy(offer_tools=False))
    loop.run("hello")
    kw = llm.calls[0]
    assert kw["tools"] is None and kw["tool_choice"] == "none"
    assert kw["messages"][0].content == loop.system_prompt_no_tools


def test_policy_tool_choice_is_sent():
    from ai_runtime_rex.core.agent.policy import AgentPolicy

    llm = Script([[_text("hi")]])
    make_loop(llm=llm, policy=AgentPolicy(tool_choice="required")).run("hello")
    assert llm.calls[0]["tool_choice"] == "required"


def test_loop_options_value_and_keyword_override():
    from ai_runtime_rex.core.agent.policy import LoopOptions

    seen = []
    opts = LoopOptions(on_token=seen.append, agent_id="opt", session_manager=Session(), hook_engine=Hooks(),
                       install_signal_handler=False, quiet=True)
    loop = AgentLoop(Config(dict(CFG)), llm_client=object(), options=opts, tool_names=["fileops"], role="REVIEWER")
    loop.on_token("t")
    assert seen == ["t"] and loop.agent_id == "opt" and loop.role == "REVIEWER"
    assert opts.role == "CODER"  # the caller's value is not changed


# --- part 2: the task tool lives in the orchestrator only ---------------------------------------------

def test_core_has_no_task_tool_module_of_its_own():
    assert not (ROOT / "ai_runtime_rex" / "core" / "tools" / "taskspawn.py").exists()


def test_old_task_tool_paths_are_aliases_of_the_orchestrator_one():
    from ai_runtime_rex.extras.orchestrator import taskspawn as real

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import ai_runtime_rex.core as core
        import ai_runtime_rex.core.tools as tools
        import ai_runtime_rex.core.tools.taskspawn as old_module
    assert old_module is real
    assert tools.TaskSpawnTool is real.TaskSpawnTool and core.TaskSpawnTool is real.TaskSpawnTool
    assert tools.create_taskspawn_tool is real.create_taskspawn_tool


def test_importing_the_engine_and_building_a_loop_loads_no_extras():
    code = ("import sys\nfrom ai_runtime_rex.core.agent.loop import AgentLoop\n"
            "import ai_runtime_rex.core, ai_runtime_rex.core.tools\n"
            "print(sorted(m for m in sys.modules if m.startswith('ai_runtime_rex.extras')))\n")
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    out = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=env, capture_output=True, text=True,
                         timeout=120, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_task_tool_is_honest_without_an_orchestrator():
    from ai_runtime_rex.extras.orchestrator.taskspawn import TaskSpawnTool

    result = TaskSpawnTool().execute(prompt="write tests", role="tester")
    assert result.success is False
    assert "not implemented" in result.error and "no subagent was created" in result.error
    assert result.result["status"] == "not_implemented" and result.result["implemented"] is False
    assert result.result["role"] == "TESTER" and result.result["max_steps"] == 15
    assert TaskSpawnTool().execute().error == "Missing required parameter: prompt"


def test_task_tool_takes_role_defaults_from_its_orchestrator():
    from ai_runtime_rex.extras.orchestrator.policy import RolePolicy
    from ai_runtime_rex.extras.orchestrator.taskspawn import TaskSpawnTool

    class Orch:
        def get_policy(self, role):
            return RolePolicy(name=role, max_steps=4, allowed_tools=["fileops"], model_class="HAIKU")

    result = TaskSpawnTool(orchestrator=Orch()).execute(prompt="p", role="CODER", max_steps=9)
    assert result.result["tools"] == ["fileops"] and result.result["model_class"] == "HAIKU"
    assert result.result["max_steps"] == 9


# --- part 2: role policy -> AgentPolicy in the orchestrator --------------------------------------------

def test_role_policy_becomes_an_agent_policy():
    from ai_runtime_rex.core.agent.policy import AgentPolicy
    from ai_runtime_rex.extras.orchestrator.policy import get_role_policy

    coder = get_role_policy("CODER")
    assert coder.agent_policy() == AgentPolicy(max_steps=25, tool_choice="auto",
                                               tool_names=tuple(coder.allowed_tools))
    assert coder.agent_policy(max_steps=5, tools=["git"]) == AgentPolicy(max_steps=5, tool_names=("git",))


def test_policy_file_reads_tool_choice(tmp_path):
    from ai_runtime_rex.extras.orchestrator.policy import load_policy_file

    path = tmp_path / "policy.yaml"
    path.write_text("roles:\n  SCOUT:\n    max_steps: 5\n    tool_choice: required\n"
                    "    allowed_tools: [\"fileops\"]\n", encoding="utf-8")
    scout = load_policy_file(path)["SCOUT"]
    assert scout.tool_choice == "required" and scout.max_steps == 5
    assert scout.agent_policy().tool_choice == "required"


def test_subagent_loop_runs_under_its_role_policy(tmp_path):
    from ai_runtime_rex.extras.orchestrator.orchestrator import AgentContext, Orchestrator, SubagentHandle

    orch = Orchestrator(project_root=tmp_path)
    ctx = AgentContext(agent_id="tester-001", role="TESTER", worktree_path=str(tmp_path), session_id="s",
                       depth=1, max_steps=15, allowed_tools=["fileops", "git", "task"], task="t")
    loop = orch._subagent_loop(SubagentHandle(agent_id=ctx.agent_id, context=ctx, _orchestrator=orch))
    try:
        assert loop.policy.max_steps == 15 and loop.state.max_steps == 15
        assert loop.policy.tool_names == ("fileops", "git")  # "task" is never given to a sub-agent
        assert sorted(loop.tools) == ["fileops", "git"]  # no task tool in a sub-agent (depth 1, D4)
        assert loop.depth == 1 and loop.role == "TESTER" and loop.agent_id == "tester-001"
    finally:
        loop.close_mcp()


def test_subagent_gets_its_task_once(tmp_path):
    import asyncio

    from ai_runtime_rex.extras.orchestrator.orchestrator import AgentContext, Orchestrator, SubagentHandle

    orch = Orchestrator(project_root=tmp_path)
    orch.history_file = tmp_path / "h.jsonl"
    seen = {}

    class Loop:
        class state:  # noqa: N801
            messages: list = []
            turn_tokens_in = 0

        def run(self, task):
            seen["messages"] = list(self.state.messages)
            seen["task"] = task
            return "done"

    orch._subagent_loop = lambda handle: Loop()
    ctx = AgentContext(agent_id="coder-001", role="CODER", worktree_path=str(tmp_path), session_id="s", task="T")
    handle = SubagentHandle(agent_id="coder-001", context=ctx, _orchestrator=orch)
    asyncio.run(orch._run_subagent(handle))
    assert seen == {"messages": [], "task": "T"}
    assert handle._result.success and handle._result.output == "done"


# --- part 2: rex.config [agent] for the plain command ---------------------------------------------------

def test_rex_config_agent_section(tmp_path):
    from ai_runtime_rex.runtime import rexconfig

    rc = rexconfig.parse("[agent]\nmax_steps = 30\ntool_choice = required\n", tmp_path / "rex.config")
    assert rc.agent["max_steps"].value == 30 and rc.agent["tool_choice"].value == "required"
    with pytest.raises(rexconfig.RexConfigError, match="max_steps"):
        rexconfig.parse("[agent]\nmax_steps = 0\n", tmp_path / "rex.config")
    with pytest.raises(rexconfig.RexConfigError, match="tool_choice"):
        rexconfig.parse("[agent]\ntool_choice = often\n", tmp_path / "rex.config")


def test_rex_config_agent_values_reach_the_config_below_env(tmp_path):
    from ai_runtime_rex.runtime import rexconfig
    from runtime.setup import apply_agent_policy

    rc = rexconfig.parse("[agent]\nmax_steps = 30\ntool_choice = none\n", tmp_path / "rex.config")
    sel = rexconfig.Selection(config=rc)
    cfg = Config(dict(CFG))
    apply_agent_policy(cfg, sel)
    assert cfg.get("agent.max_steps") == 30 and cfg.get("agent.tool_choice") == "none"
    cfg = Config({**CFG, "agent": {"max_steps": 8}})  # e.g. from AI_REX_AGENT__MAX_STEPS
    apply_agent_policy(cfg, sel)
    assert cfg.get("agent.max_steps") == 8 and cfg.get("agent.tool_choice") == "none"
    cfg = Config(dict(CFG))
    apply_agent_policy(cfg, rexconfig.Selection())
    assert cfg.get("agent.max_steps", None) in (None, 60)


def test_rex_config_tool_choices_match_the_engine():
    from ai_runtime_rex.core.agent.policy import TOOL_CHOICES
    from ai_runtime_rex.runtime import rexconfig

    assert rexconfig.TOOL_CHOICES == TOOL_CHOICES
