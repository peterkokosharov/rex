# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""The pre_tool hook of a call that works on the host (MCP, git) judges the files as the call will find them: the
guard copy is synced before the gate, not only before the call (0.5.5)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest

from ai_runtime_rex.core.agent import create_agent_loop, loop as loopmod
from ai_runtime_rex.core.agent.gate import GateDecision
from ai_runtime_rex.core.agent.tool_calls import execute_tool_calls
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm import ChatCompletionChunk, ToolCall
from ai_runtime_rex.core.tools import mcp_tool
from rex_tools import git as gitmod

LLM = {"base_url": "http://127.0.0.1:9", "api_key": "none", "model": "m"}


def run_call(tool, arguments, order, tmp_path, monkeypatch, allow=False):
    monkeypatch.chdir(tmp_path)
    fake = SimpleNamespace(model="m", context_window=lambda model=None: None)
    with mock.patch.object(loopmod.LiteLLMClient, "from_config", return_value=fake):
        loop = create_agent_loop(Config({"liteLLM": LLM}))
    loop.tools[tool.name] = tool
    loop.gate = SimpleNamespace(check=lambda *a: order.append("hook") or GateDecision(allow, "no", "hook"),
                                post=lambda *a: None)
    execute_tool_calls(loop, [ToolCall(id="c1", type="function",
                                       function={"name": tool.name, "arguments": arguments})])
    return str(loop.state.messages[-1].content)


@pytest.mark.parametrize("read_only", [False, True])
def test_an_mcp_call_is_synced_before_the_hook(tmp_path, monkeypatch, read_only):
    order = []
    monkeypatch.setattr(mcp_tool, "turn_end", lambda: order.append("sync"))
    tool = mcp_tool.McpTool("s", None, "t", "", {}, read_only=read_only)
    run_call(tool, "{}", order, tmp_path, monkeypatch)
    assert order == ["sync", "hook"]


def test_a_git_call_is_synced_before_the_hook_and_a_failed_sync_stops_it(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(gitmod, "sync_before_git", lambda: order.append("sync"))
    run_call(gitmod.GitTool(), '{"operation": "status"}', order, tmp_path, monkeypatch)
    assert order == ["sync", "hook"]

    def broken():
        raise RuntimeError("git was not run: the copy sync failed first")

    order.clear()
    monkeypatch.setattr(gitmod, "sync_before_git", broken)
    seen = run_call(gitmod.GitTool(), '{"operation": "status"}', order, tmp_path, monkeypatch)
    assert order == [] and "sync failed" in seen


def test_local_git_syncs_nothing(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(gitmod, "sync_before_git", lambda: order.append("sync"))
    tool = gitmod.GitTool(Config({"cli": {"unsafe_local_tools": True}}))
    run_call(tool, '{"operation": "status"}', order, tmp_path, monkeypatch)
    assert order == ["hook"]


def test_a_turn_syncs_before_the_model_is_asked_and_after_it_answers(tmp_path, monkeypatch):
    """The start-of-turn sync brings the user's edits into the copy before the model reads anything (0.5.2)."""
    monkeypatch.chdir(tmp_path)
    order = []

    def chat_completion(messages, **kwargs):
        order.append("model")
        yield ChatCompletionChunk(id="1", model="m", created=0,
                                  choices=[{"delta": {"content": "done"}, "finish_reason": "stop"}])

    fake = SimpleNamespace(model="m", context_window=lambda model=None: None, chat_completion=chat_completion)
    monkeypatch.setattr(loopmod, "turn_end", lambda: order.append("sync"))
    with mock.patch.object(loopmod.LiteLLMClient, "from_config", return_value=fake):
        assert create_agent_loop(Config({"liteLLM": LLM})).run("hello") == "done"
    assert order == ["sync", "model", "sync"]


def test_nothing_is_synced_between_the_hook_and_the_call(tmp_path, monkeypatch):
    """A second sync after the hook would let a background process swap the file the hook has just judged (0.5.5)."""
    order = []
    monkeypatch.setattr(mcp_tool, "turn_end", lambda: order.append("sync"))
    monkeypatch.setattr(gitmod, "sync_before_git", lambda: order.append("sync"))

    class Server:
        def call_tool(self, name, args):
            order.append("call")
            return {"content": [{"type": "text", "text": "ok"}]}

    git = gitmod.GitTool()
    monkeypatch.setattr(git, "_get_guard", lambda: SimpleNamespace(workspace=tmp_path))
    monkeypatch.setattr(git, "_exec_local", lambda operation, **kw: order.append("call"))
    for tool, arguments, after in ((mcp_tool.McpTool("s", Server(), "t", "", {}), "{}", ["sync"]),
                                   (git, '{"operation": "status"}', [])):
        order.clear()
        run_call(tool, arguments, order, tmp_path, monkeypatch, allow=True)
        assert order == ["sync", "hook", "call", *after]
        order.clear()
        tool.execute(**({"operation": "status"} if tool is git else {}))  # a caller without a gate still syncs
        assert order[:2] == ["sync", "call"]
