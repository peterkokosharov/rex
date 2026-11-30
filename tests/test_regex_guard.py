# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""regex_guard accepts the ordinary shapes and still refuses the catastrophic ones (review 2026-11-30 LOW)."""

import pytest

from ai_runtime_rex.core.tools.regex_guard import compile_safe


@pytest.mark.parametrize("pattern", [
    r"(foo|bar)+", r"(?:a|b)*c", r"([a-z]+\s)*$", r"(\w+\s)*", r"(abc)+", r"(a|b|c){2,}", r"(ab|ac)*",
    r"a+b+", r"foo(bar)?", r"[(a+]+",
])
def test_safe_patterns_are_accepted(pattern):
    assert compile_safe(pattern).pattern == pattern


@pytest.mark.parametrize("pattern", [
    "(a+)+$", "(a*)*b", "(a|aa)+$", "(a|a)*", "(.*a)+", "((a)+)+", "(a+b*)+", "(a+a)+", "(.|a)*", "(?:a+)*",
])
def test_catastrophic_patterns_are_refused(pattern):
    with pytest.raises(ValueError, match="refused"):
        compile_safe(pattern)
