# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Cleanup plan step 13, characterisation (written before the change): the default single agent.

It pins: 60 steps unless
``agent.max_steps`` says otherwise, tools always offered with ``tool_choice="auto"`` and the tool system prompt,
no ``task`` tool among the defaults, the flat ``AgentLoop`` keywords. Fakes only; no network.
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


# --- part 1: the default single agent (characterisation) -----------------------------------------------

def test_default_step_budget_is_60():
    assert make_loop().state.max_steps == 60


def test_step_budget_from_config():
    assert make_loop({**CFG, "agent": {"max_steps": 7}}).state.max_steps == 7
    assert make_loop({**CFG, "agent": {"max_steps": "9"}}).state.max_steps == 9


def test_tools_always_offered_with_auto_choice_and_tool_prompt():
    llm = Script([[_text("hi")]])
    loop = make_loop(llm=llm)
    assert loop.run("hello") == "hi"
    (kw,) = llm.calls
    assert kw["tools"] == loop.tool_schemas and kw["tools"]
    assert kw["tool_choice"] == "auto"
    assert kw["messages"][0].content == loop.system_prompt


def test_no_tools_means_no_schemas_and_choice_none():
    llm = Script([[_text("hi")]])
    loop = make_loop(llm=llm, tool_names=[])
    loop.run("hello")
    assert llm.calls[0]["tools"] is None and llm.calls[0]["tool_choice"] == "none"


def test_running_out_of_steps_says_so():
    llm = Script([[_call("c1")], [_call("c2")]])
    loop = make_loop({**CFG, "agent": {"max_steps": 2}}, llm=llm)
    assert loop.run("go") == "[Reached the maximum of 2 steps]"
    assert len(llm.calls) == 2


def test_task_tool_is_not_a_default_tool():
    loop = make_loop(tool_names=["*"])  # every built-in tool; "*" starts no MCP server
    assert "task" not in loop.tools
    assert "fileops" in loop.tools and "bash" in loop.tools


def test_flat_keywords_still_work_and_unknown_ones_fail():
    tokens = []
    loop = make_loop(on_token=tokens.append, agent_id="a1", role="TESTER", depth=1)
    loop.on_token("x")
    assert tokens == ["x"]
    assert (loop.agent_id, loop.role, loop.depth) == ("a1", "TESTER", 1)
    with pytest.raises(TypeError):
        make_loop(no_such_option=1)
