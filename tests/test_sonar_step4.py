# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Step 4 of the cleanup plan: the regexes Sonar flagged as backtracking-prone stay linear on hostile input,
and the rewrites keep their behaviour."""
from __future__ import annotations

import time

import pytest

from ai_runtime_rex.core.agent import context as ctx
from ai_runtime_rex.core.profiles import profile_from_agents_md
from ai_runtime_rex.core.tools import bash
from ai_runtime_rex.core.tools.engines import bing, duckduckgo
from ai_runtime_rex.runtime import rexconfig

BUDGET = 1.0  # seconds; the quadratic forms needed many seconds on these sizes


def _fast(fn) -> None:
    start = time.perf_counter()
    fn()
    assert time.perf_counter() - start < BUDGET


def test_shell_family_long_trailing_run_is_fast_and_unchanged():
    _fast(lambda: bash.shell_family("-" * 200_000 + "x"))
    assert bash.shell_family("/usr/bin/bash5.2") == "bash"
    assert bash.shell_family(r"C:\Git\bin\ksh93.exe") == "ksh"
    assert bash.shell_family("zsh-5.9") == "zsh"
    assert bash.shell_family("---") == "sh"


def test_rexconfig_option_line_long_whitespace_is_fast_and_unchanged():
    _fast(lambda: rexconfig._OPTION_LINE.match("k" + " " * 200_000 + "x"))
    m = rexconfig._OPTION_LINE.match("base_url   = http://x")
    assert m and m.group(1).strip() == "base_url"
    assert rexconfig._OPTION_LINE.match("key: v").group(1) == "key"
    assert rexconfig._OPTION_LINE.match("# comment = 1") is None
    assert rexconfig._OPTION_LINE.match("[section]") is None


def test_rexconfig_env_name_is_ascii_only():
    assert rexconfig._ENV_NAME.match("MY_KEY_1")
    assert not rexconfig._ENV_NAME.match("1KEY")
    assert not rexconfig._ENV_NAME.match("K\u00e9Y")


def test_profile_line_long_spaces_is_fast_and_unchanged():
    _fast(lambda: profile_from_agents_md("ai-rex-profile: x" + " " * 200_000 + "\n"))
    assert profile_from_agents_md("ai-rex-profile: coder") == "coder"
    assert profile_from_agents_md("<!-- ai-rex-profile: coder -->") == "coder"
    assert profile_from_agents_md("<!--ai-rex-profile:reviewer-->") == "reviewer"
    assert profile_from_agents_md("> ai-rex-profile :   a b  ") == "a b"
    assert profile_from_agents_md("```\nai-rex-profile: no\n```\nai-rex-profile: yes") == "yes"


def test_size_regex_long_digit_run_is_fast_and_unchanged():
    _fast(lambda: ctx._SIZE_RE.search("1" * 200_000 + "x"))
    m = ctx._SIZE_RE.search("window 128k tokens")
    assert m and m.group(1) == "128" and m.group(2) == "k"
    m = ctx._SIZE_RE.search("1.5 M")
    assert m and m.group(1) == "1.5" and m.group(2).lower() == "m"
    assert ctx._SIZE_RE.search("12kb") is None


@pytest.mark.parametrize("module", [bing, duckduckgo])
def test_engine_title_regex_long_attributes_are_fast(module):
    import inspect
    import re
    src = inspect.getsource(module)
    pattern = re.search(r"r'((?:<h2|data-testid)[^\n]*?)',\n", src)
    assert pattern, "title pattern not found"
    rx = re.compile(pattern.group(1), re.IGNORECASE | re.DOTALL)
    hostile = ('<h2 class="' + "a " * 100_000 + '">' if module is bing else
               'data-testid="result-title-a" ' + "x " * 100_000)
    _fast(lambda: rx.search(hostile))
    if module is bing:
        ok = '<h2 class="t"><a class="c" href="https://e.org/p" id="1">Title</a></h2>'
    else:
        ok = 'data-testid="result-title-a" class="c" href="https://e.org/p" x="1">Title</a>'
    m = rx.search(ok)
    assert m and m.group(1) == "https://e.org/p" and m.group(2) == "Title"
