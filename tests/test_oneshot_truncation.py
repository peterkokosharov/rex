# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""``-o FILE`` keeps whatever text was produced when the answer was cut off at the output limit."""

from __future__ import annotations

import io

import pytest

from runtime.oneshot import Options, run_oneshot
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm.client import ChatCompletionChunk

CFG = Config({"liteLLM": {"base_url": "http://d:4000", "api_key": "k", "model": "m"}, "cli": {"unsafe_local_tools": True}})


def _text(t, finish="stop"):
    return ChatCompletionChunk(choices=[{"delta": {"content": t}, "finish_reason": finish}])


class _Script:
    default_model = "m"

    def __init__(self, replies):
        self.replies = list(replies)

    def chat_completion(self, **kw):
        return iter(self.replies.pop(0))


def _go(tmp_path, replies, **opt):
    out = tmp_path / "out.md"
    err = io.StringIO()
    code = run_oneshot(CFG, Options(text="hi", output=str(out), no_tools=True, **opt),
                       llm_factory=lambda: _Script(replies), stdin=io.StringIO(""), stdout=io.StringIO(), stderr=err)
    return code, out, err.getvalue()


@pytest.mark.parametrize("buffered", [False, True])
def test_continued_answer_is_written(tmp_path, buffered):
    code, out, _ = _go(tmp_path, [[_text("first half ", "length")], [_text("second half")]], buffered=buffered)
    assert code == 0 and out.read_text(encoding="utf-8") == "first half second half\n"


@pytest.mark.parametrize("buffered", [False, True])
def test_truncated_then_silent_continuation_keeps_partial_and_warns(tmp_path, buffered, capsys):
    code, out, err = _go(tmp_path, [[_text("partial text", "length")], [_text("")]], buffered=buffered)
    assert out.read_text(encoding="utf-8").startswith("partial text")
    assert "output truncated" in capsys.readouterr().err


@pytest.mark.parametrize("buffered", [False, True])
def test_truncated_twice_keeps_everything_and_warns(tmp_path, buffered, capsys):
    code, out, err = _go(tmp_path, [[_text("one ", "length")], [_text("two ", "length")]], buffered=buffered)
    assert out.read_text(encoding="utf-8").startswith("one two")
    assert "output truncated" in capsys.readouterr().err


def test_loop_returns_the_partial_text_when_the_continuation_is_empty(capsys):
    from ai_runtime_rex.core.agent import create_agent_loop
    loop = create_agent_loop(CFG)
    loop.llm = _Script([[_text("partial", "length")], [_text("")]])
    assert loop.run("go") == "partial"
    assert "output truncated" in capsys.readouterr().err


def _tool_chunk(name="bash", args='{"command": "echo hi"}'):
    return ChatCompletionChunk(choices=[{"delta": {"tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": name, "arguments": args}}]}, "finish_reason": "tool_calls"}])


def test_cut_off_reply_on_the_last_step_keeps_the_text_in_the_result(capsys):
    from ai_runtime_rex.core.agent import create_agent_loop
    loop = create_agent_loop(CFG)
    loop.state.max_steps = 1
    loop.llm = _Script([[_text("half an answer", "length")]])
    result = loop.run("go")
    assert result.startswith("half an answer") and "Reached the maximum of 1 steps" in result


def test_cut_off_text_survives_a_continuation_that_turns_into_tool_calls(capsys):
    from ai_runtime_rex.core.agent import create_agent_loop
    loop = create_agent_loop(CFG)
    loop.llm = _Script([[_text("first part ", "length")], [_tool_chunk()], [_text("the end")]])
    result = loop.run("go")
    assert result.startswith("first part") and result.endswith("the end")
