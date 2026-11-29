# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5
# Licensed under MIT License

"""Regression tests for the review of wrong NOSONAR justifications.

Each rewritten regex gets a timing bound on the pathological input that was slow before (quadratic or cubic
backtracking) and an equivalence check against the old pattern on realistic and random inputs. The
orchestrator part checks that a sub-agent run no longer blocks the event loop and that
``remove_worktree(keep_changes=True)`` refuses instead of silently discarding changes.
"""

from __future__ import annotations

import asyncio
import random
import re
import threading
import time

import pytest

from ai_runtime_rex.core.permissions import bash_parse
from ai_runtime_rex.core.permissions.rules import RuleParseError, parse_rule
from ai_runtime_rex.core.profiles import _PROFILE_LINE

FAST = 0.2  # seconds


def _timed(fn, *args):
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


# --- 1. bash_parse brace expansion ---------------------------------------------------------------------------

OLD_BRACE = re.compile(r"\{([^{}\s]*,[^{}\s]*)\}")
NEW_BRACE = re.compile(r"\{([^{},\s]*+,[^{}\s]*+)\}")


def _brace_matches(pattern, text):
    return [(m.span(), m.group(1)) for m in pattern.finditer(text)]


def test_brace_pattern_in_source_is_the_linear_one():
    import inspect
    assert NEW_BRACE.pattern in inspect.getsource(bash_parse._expand_variants)


@pytest.mark.parametrize("text", [
    "rm -rf /{etc,usr}", "echo {a,b,c}", "cp f{,.bak}", "x{a,}", "{,}", "{a,b}{c,d}", "{{a,b}}", "{a,b",
    "a,b}", "{a b,c}", "${x,y}", "{a,{b,c}}", "mv {foo,bar}/x{1,2,3}.txt", "{}", "{a}", "{,,,}", "{a,b,}",
])
def test_brace_pattern_equivalent_on_real_expansions(text):
    assert _brace_matches(NEW_BRACE, text) == _brace_matches(OLD_BRACE, text)


def test_brace_pattern_equivalent_on_random_inputs():
    rng = random.Random(1234)
    for _ in range(3000):
        text = "".join(rng.choice("{},a b,\t$") for _ in range(rng.randint(0, 14)))
        assert _brace_matches(NEW_BRACE, text) == _brace_matches(OLD_BRACE, text), text


def test_brace_pattern_linear_on_pathological_input():
    assert _timed(NEW_BRACE.sub, "", "{" + "," * 20000) < FAST
    assert _timed(bash_parse._expand_variants, "{" + "," * 20000, {}) < FAST


# --- 2. permission rule parsing --------------------------------------------------------------------------------

OLD_RULE = re.compile(r"^\s*([^()\s][^()]*?)\s*(?:\((.*)\))?\s*$", re.DOTALL)


def _old_parse(text):
    """The old parse_rule, regex based: (tool, spec) or 'bad' / 'empty-spec'."""
    m = OLD_RULE.match(text)
    if not m:
        return "bad"
    tool, spec = m.group(1).strip(), m.group(2)
    if spec is not None:
        spec = spec.strip()
        if spec == "":
            return "empty-spec"
    return tool, spec


def _new_parse(text):
    try:
        rule = parse_rule(text, "allow")
    except RuleParseError as e:
        return "empty-spec" if "empty spec" in str(e) else "bad"
    return rule.tool, rule.spec


@pytest.mark.parametrize("text", [
    "Bash", "Bash(git status)", "  Bash ( git * ) ", "Read(./src/**)", "WebFetch(domain:example.com)",
    "mcp__server__tool", "Bash()", "Bash(  )", "Bash(a) x)", "Bash(echo (x))", "(x)", ")x(", "Bash)", "Bash(",
    "Bash(x", "Edit(a\nb)", "Bash x(y)", "Bash(x) ", "\tRead\n", "Bash(x)y", "Bash(x)\n",
])
def test_rule_parse_equivalent_on_real_rules(text):
    assert _new_parse(text) == _old_parse(text)


def test_rule_parse_equivalent_on_random_inputs():
    rng = random.Random(4321)
    for _ in range(5000):
        text = "".join(rng.choice("ab ()\t\n:*") for _ in range(rng.randint(1, 12)))
        if text.strip():
            assert _new_parse(text) == _old_parse(text), repr(text)


def test_rule_parse_linear_on_pathological_input():
    for text in ("a" + " " * 800 + "b(", "a" + " " * 20000 + "b(", "a(" + " " * 20000 + "b"):
        assert _timed(_new_parse, text) < FAST
        assert _new_parse(text) == "bad"


# --- 5. profile line in AGENTS.md -------------------------------------------------------------------------------

OLD_PROFILE = re.compile(r"^[ \t>]*(?:<!--)?[ \t]*ai-rex-profile[ \t]*:([^\n]*)$", re.IGNORECASE | re.MULTILINE)


def _profile_matches(pattern, text):
    return [(m.span(), m.group(1)) for m in pattern.finditer(text)]


@pytest.mark.parametrize("text", [
    "ai-rex-profile: java", "  > ai-rex-profile : programming/java -->", "<!-- ai-rex-profile: python -->",
    "> > <!--\tAI-REX-PROFILE:x", "<!--ai-rex-profile:", "text\nai-rex-profile: a\nmore", "x ai-rex-profile: no",
    "<!-- <!-- ai-rex-profile: no", "   \n\t>\nai-rex-profile:  y  ", "ai-rex-profile java",
])
def test_profile_line_equivalent_on_real_lines(text):
    assert _profile_matches(_PROFILE_LINE, text) == _profile_matches(OLD_PROFILE, text)


def test_profile_line_equivalent_on_random_inputs():
    rng = random.Random(99)
    pieces = [" ", "\t", ">", "<!--", "ai-rex-profile", ":", "x", "\n", "-->", "A"]
    for _ in range(3000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 10)))
        assert _profile_matches(_PROFILE_LINE, text) == _profile_matches(OLD_PROFILE, text), repr(text)


def test_profile_line_linear_on_long_blank_line():
    assert _timed(_PROFILE_LINE.findall, " " * 16 * 1024) < FAST
    assert _timed(_PROFILE_LINE.findall, "<!--" + " " * 16 * 1024) < FAST


# --- 3./4. orchestrator --------------------------------------------------------------------------------------

def _orchestrator(tmp_path):
    from ai_runtime_rex.extras.orchestrator.orchestrator import Orchestrator
    orch = Orchestrator(project_root=tmp_path)
    orch.history_file = tmp_path / "h.jsonl"
    return orch


def test_subagent_run_does_not_block_the_event_loop(tmp_path):
    from ai_runtime_rex.extras.orchestrator.orchestrator import AgentContext, SubagentHandle

    orch = _orchestrator(tmp_path)
    seen = {}

    class Loop:
        class state:  # noqa: N801
            turn_tokens_in = 0

        def run(self, task):
            seen["thread"] = threading.current_thread()
            time.sleep(0.3)
            return "done"

    orch._subagent_loop = lambda handle: Loop()
    ctx = AgentContext(agent_id="coder-001", role="CODER", worktree_path=str(tmp_path), session_id="s", task="T")
    handle = SubagentHandle(agent_id="coder-001", context=ctx, _orchestrator=orch)

    async def main():
        ticks = 0
        task = asyncio.create_task(orch._run_subagent(handle))
        while not task.done():
            ticks += 1
            await asyncio.sleep(0.01)
        return ticks

    ticks = asyncio.run(main())
    assert ticks >= 5  # the loop kept running while the sub-agent slept
    assert seen["thread"] is not threading.main_thread()
    assert handle._result.success and handle._result.output == "done"


def test_remove_worktree_refuses_keep_changes(tmp_path):
    orch = _orchestrator(tmp_path)
    orch.worktrees["coder-001"] = str(tmp_path / "wt")
    with pytest.raises(NotImplementedError):
        asyncio.run(orch.remove_worktree("coder-001", keep_changes=True))
    assert "coder-001" in orch.worktrees  # nothing was removed
    assert asyncio.run(orch.remove_worktree("missing")) is False


# --- cancelling a sub-agent ----------------------------------------------------------------------------------

class _BlockingLoop:
    """Fake AgentLoop whose run() blocks until cancel() (as the real loop stops at its next interrupt check)."""

    class state:  # noqa: N801
        turn_tokens_in = 0

    def __init__(self):
        self.started = threading.Event()
        self.stop = threading.Event()
        self.ended = threading.Event()

    def run(self, task):
        self.started.set()
        self.stop.wait(5)
        self.ended.set()
        return "interrupted"

    def cancel(self):
        self.stop.set()


def _handle(orch, tmp_path):
    from ai_runtime_rex.extras.orchestrator.orchestrator import AgentContext, SubagentHandle
    ctx = AgentContext(agent_id="coder-001", role="CODER", worktree_path=str(tmp_path), session_id="s", task="T")
    return SubagentHandle(agent_id="coder-001", context=ctx, _orchestrator=orch)


def _history(orch):
    import json
    return [json.loads(line) for line in orch.history_file.read_text(encoding="utf-8").splitlines()]


def test_cancel_running_subagent_wakes_waiters_and_stops_the_worker(tmp_path):
    orch = _orchestrator(tmp_path)
    fake = _BlockingLoop()
    orch._subagent_loop = lambda handle: fake

    async def main():
        handle = await orch.spawn_subagent(task="T", role="CODER", worktree=False)
        waiter = asyncio.create_task(handle.wait())
        while not fake.started.is_set():
            await asyncio.sleep(0.01)
        await asyncio.wait_for(handle.cancel(), 2)
        return await asyncio.wait_for(waiter, 2)

    start = time.perf_counter()
    result = asyncio.run(main())  # also returns only when the worker thread has ended (executor shutdown)
    assert time.perf_counter() - start < 3
    assert fake.ended.is_set()
    assert not result.success and result.error == "cancelled"
    assert {"type": "agent_cancelled", "agent_id": "coder-001"} in _history(orch)


def test_cancel_before_start_still_finishes_the_handle(tmp_path):
    orch = _orchestrator(tmp_path)
    called = []
    orch._subagent_loop = lambda handle: called.append(1)

    async def main():
        handle = await orch.spawn_subagent(task="T", role="CODER", worktree=False)
        handle._task.cancel()  # before the coroutine ever ran
        return await asyncio.wait_for(handle.wait(), 2)

    result = asyncio.run(main())
    assert not called
    assert not result.success and result.error == "cancelled"
    assert _history(orch)[-1] == {"type": "agent_cancelled", "agent_id": "coder-001"}


def test_early_cancel_of_the_agent_loop_is_not_lost(capsys):
    from ai_runtime_rex.core.agent import LoopOptions, create_agent_loop
    from ai_runtime_rex.core.config import Config

    config = Config({"liteLLM": {"base_url": "http://127.0.0.1:9", "api_key": "dummy", "model": "m"}})
    loop = create_agent_loop(config=config, options=LoopOptions(agent_id="sub-1", role="CODER", depth=1))

    def no_llm(*a, **k):
        raise AssertionError("the model was called after cancel()")

    loop._get_llm_response = no_llm
    loop.cancel()  # before run(): _run_request clears the interrupt event, the sticky flag survives
    loop.run("task")
    assert loop.state.interrupted
    loop.run("second task")  # sticky: a cancelled loop stays stopped
    assert loop.state.interrupted
    assert "[Interrupted]" not in capsys.readouterr().err


def test_orchestrator_keeps_the_callers_session_id(tmp_path):
    from ai_runtime_rex.extras.orchestrator.orchestrator import Orchestrator
    assert Orchestrator(project_root=tmp_path, session_id="my-session").session_id == "my-session"
    assert re.fullmatch(r"session-\d{8}-\d{6}", Orchestrator(project_root=tmp_path).session_id)
