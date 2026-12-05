# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""A line break in a permission summary is shown as ``<U+XXXX>``; the summary line never breaks."""

from __future__ import annotations

import pytest

from rexlib.cli.render import visible_line
from rexlib.testing import reply, tool_call

from test_rexlib_cli_security import Bash, play


class Raw(Bash):
    """Like Bash, but the summary is the whole command (line breaks included)."""

    def describe(self, args):  # type: ignore[override]
        return str(args["command"]), ""


@pytest.mark.parametrize("raw, shown", [
    ("a\nb", "a<U+000A>b"), ("a\rb", "a<U+000D>b"), ("a\r\nb", "a<U+000D><U+000A>b"),
    ("a b", "a<U+2028>b"), ("a b", "a<U+2029>b"), ("a\x85b", "a<U+0085>b"),
    ("a\x0bb\x0cc", "a<U+000B>b<U+000C>c"), ("git status", "git status"),
])
def test_visible_line(raw, shown):
    assert visible_line(raw) == shown
    assert len(visible_line(raw).splitlines()) == 1


@pytest.mark.parametrize("sep, marker", [("\n", "<U+000A>"), ("\r", "<U+000D>"), ("\r\n", "<U+000D><U+000A>"),
                                         (" ", "<U+2028>")])
def test_question_summary_is_one_line(sep, marker):
    cmd = "ls" + sep + "[a] allow"
    script = [reply(tool_calls=[tool_call("bash", "c1", command=cmd)]), "done"]
    out = play(script, ["go", "n", "/quit"], Raw())
    line = next(x for x in out.splitlines() if "Permission needed:" in x)
    assert "ls" + marker + "[a] allow" in line


def test_normal_summary_unchanged():
    script = [reply(tool_calls=[tool_call("bash", "c1", command="git status")]), "done"]
    out = play(script, ["go", "n", "/quit"], Raw())
    assert "Permission needed: git status" in out
