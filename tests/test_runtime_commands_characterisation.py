# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Characterisation tests for runtime/commands.py (the /guard, /agent, /tool and /history slash commands).

Written before the commands were split out of register_runtime_commands: they pin today's output and exit codes.
The factories the commands import lazily are replaced with small fakes.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import ai_runtime_rex.core.agent as agent_mod
import ai_runtime_rex.core.guard as guard_mod
import ai_runtime_rex.core.session as session_mod
import ai_runtime_rex.core.tools as tools_mod
from ai_runtime_rex.core import CommandRegistry, Config
from runtime.commands import register_runtime_commands


@pytest.fixture
def run(capsys):
    registry = CommandRegistry()
    register_runtime_commands(registry, Config({}))

    def _run(name, **args):
        code = registry.execute(name, args)
        return code, capsys.readouterr().out
    return _run


def test_registers_the_four_commands(run):
    registry = CommandRegistry()
    register_runtime_commands(registry, Config({}))
    assert registry.list_commands() == ["agent", "guard", "history", "sync", "tool"]
    assert registry.get_help("guard") == "Manage the Docker guard"
    assert registry.get_help("tool") == "Run a tool directly"


def test_guard_actions(run, monkeypatch):
    calls = []
    client = SimpleNamespace(start=lambda: calls.append("start"), stop=lambda: calls.append("stop"))
    monkeypatch.setattr(guard_mod, "get_guard_client", lambda config: client)
    assert run("guard", _0="start") == (0, "Guard container started\n")
    assert run("guard", _0="stop") == (0, "Guard container stopped\n")
    assert run("guard") == (0, "Guard status: not implemented\n")
    assert run("guard", _0="bogus") == (0, "Unknown action: bogus. Use: start, stop, status\n")
    assert calls == ["start", "stop"]


def test_agent_actions(run, monkeypatch):
    loop = SimpleNamespace(state=SimpleNamespace(max_steps=7), tools={"bash": 1, "git": 2},
                           llm=SimpleNamespace(default_model="m1"))
    monkeypatch.setattr(agent_mod, "create_agent_loop", lambda config: loop)
    assert run("agent") == (0, "Max steps: 7\nTools: bash, git\nModel: m1\n")
    assert run("agent", _0="reset") == (0, "The agent will restart on the next command\n")
    assert run("agent", _0="x") == (0, "Unknown action: x\n")


def test_tool_needs_a_name(run):
    assert run("tool") == (1, "Usage: /tool <name> [args...]\n")


def test_tool_with_a_name_fails_today_on_a_missing_import(run):
    # Known defect kept as it is (no behaviour change in the Sonar pass): ai_runtime_rex.core.tools has no
    # get_registry, so /tool <name> raises ImportError. Fix the import and replace this test together.
    assert not hasattr(tools_mod, "get_registry")
    with pytest.raises(ImportError, match="get_registry"):
        run("tool", _0="echo")


def test_history_actions(run, monkeypatch, tmp_path):
    log = []
    entry = SimpleNamespace(timestamp="t1", type="chat", data={"a": 1})

    class Session:
        def get_history(self, limit=None):
            log.append(("history", limit))
            return [entry]

        def new_session(self):
            log.append(("new",))

        def export_json(self, path):
            log.append(("export", path))

    monkeypatch.setattr(session_mod, "create_session_manager", Session)
    assert run("history") == (0, "[t1] chat: {'a': 1}\n")
    assert run("history", limit=3) == (0, "[t1] chat: {'a': 1}\n")
    assert run("history", _0="clear") == (0, "History cleared\n")
    target = str(tmp_path / "x.json")
    assert run("history", _0="export", _1=target) == (0, f"Exported to {target}\n")
    assert run("history", _0="other") == (0, "")
    assert log == [("history", 20), ("history", 3), ("new",), ("export", Path(target))]
