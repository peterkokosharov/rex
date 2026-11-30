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


@pytest.mark.parametrize("pattern", [
    r"([A-Z][a-z]+)+", r"(\s+\w+)*", r"(,\s*\w+)*", r"(\.\w+)+$", r"(/[^/]+)+", r"(foo|foobar)+",
    r"([^,]+,)*", r"([^,]+,)*[^,]+$", r"([^/]+/)+x", r"([^;]*;)+",
])
def test_ordinary_repeated_groups_are_accepted(pattern):
    assert compile_safe(pattern).pattern == pattern


@pytest.mark.parametrize("pattern", ["((a+))+$", "(?:(?:a+))+$", "([^,]+,?)*$", "([^,]+a)*$", "([^,]+)+$", "a*a*a*b", ".*.*.*x", "(a|aa)*"])
def test_wrapped_and_adjacent_repeats_are_refused(pattern):
    with pytest.raises(ValueError, match="refused"):
        compile_safe(pattern)


def test_grep_deadline_is_checked_inside_the_line_loop(tmp_path, monkeypatch):
    import re
    from ai_runtime_rex.core.tools import fileops
    f = tmp_path / "big.txt"
    f.write_text("x\n" * 50, encoding="utf-8")
    ticks = iter(range(0, 1000))
    monkeypatch.setattr(fileops.time, "monotonic", lambda: next(ticks))
    matches: list = []
    assert fileops._grep_file(f, "big.txt", re.compile("x"), matches, deadline=5) is True
    assert 0 < len(matches) < 50


def test_guard_mode_grep_gets_the_same_regex_check_on_the_host():
    """A catastrophic pattern must not reach the single-threaded container (audit 2026-11-30, haiku #3)."""
    from unittest.mock import MagicMock

    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.tools.fileops import FileOpsTool
    tool = FileOpsTool(Config({}))
    guard = MagicMock()
    tool._guard = guard
    with pytest.raises(ValueError, match="refused"):
        tool.execute(operation="grep", pattern="(a+)+$", path=".")
    guard.fs_grep.assert_not_called()
    guard.fs_grep.return_value = []
    tool.execute(operation="grep", pattern="needle", path=".")
    guard.fs_grep.assert_called_once()
