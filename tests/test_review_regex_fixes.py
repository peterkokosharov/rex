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
