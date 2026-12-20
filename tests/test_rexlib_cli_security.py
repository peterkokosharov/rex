# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.cli`` security fixes of the pre-release audit (B1, B2, I6, Ctrl-C at a question), from its proof script.

- B1: "always" is keyed on the full arguments, never on the display summary (a second line hid ``rm -rf ~``).
- B2: control characters from outside (model tokens, tool summaries and details, server errors) never reach the
  terminal; the question shows the whole command, clipped with a "(N more lines)" note.
- I6: an exception in a turn or a command is one ``Error: <Type>`` line, the session goes on.
- Ctrl-C at a permission question cancels the whole turn.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import Any

from rexlib import GatewayConfig, GatewayOptions, ProviderError, Tool, ToolPolicy, cli, detect_container
from rexlib.cli.console import clean
from rexlib.cli.permissions import DETAIL_LINES, always_key
from rexlib.cli.render import DETAIL_WIDTH, render_detail, visible
from rexlib.testing import FakeProvider, reply, tool_call
from rexlib.tools.base import ToolSchema, default_describe

CONFIG = GatewayConfig.from_dict({"models": {"a": {"provider": "fake"}}, "classes": {"main": ["a"]}})
ESC = "\x1b"
CSI_ERASE = ESC + "[2K" + ESC + "[1G"
OSC52 = ESC + "]52;c;ZXZpbA==\x07"


class Bash(Tool):
    """The proof script's tool: records each command, describes like rex's bash (summary = first line)."""

    def __init__(self) -> None:
        super().__init__("bash", "run", ToolSchema("bash", "run", {"type": "object",
                                                                   "properties": {"command": {"type": "string"}}}))
        self.ran: list[str] = []

    def execute(self, command: str) -> str:
        self.ran.append(command)
        return "ok"


def play(script: Sequence[Any], lines: Sequence[Any], tool: Tool | None = None, **options: Any) -> str:
    out = io.StringIO()
    feed = iter(lines)

    def input_fn(prompt: str) -> str:
        out.write(prompt)
        item = next(feed, EOFError)
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item
        out.write(str(item) + "\n")
        return str(item)

    container = detect_container(channel="cli", interactive=True, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=input_fn, output=out,
                          gateway_options=GatewayOptions(providers={"a": FakeProvider(list(script))}), **options)
    assert cli.workflow(CONFIG, container, tools=[tool] if tool else [], options=opts) == 0
    return out.getvalue()


def _no_outside_escapes(out: str) -> None:
    """Only the console's own colour codes (ESC [ digits m) may remain."""
    rest = out
    for code in ("\x1b[0m", "\x1b[90m", "\x1b[31m", "\x1b[36m", "\x1b[33m"):
        rest = rest.replace(code, "")
    assert ESC not in rest and "\x07" not in rest and "\x9b" not in rest


def test_b1_always_is_keyed_on_the_full_arguments():
    bash = Bash()
    script = [reply(tool_calls=[tool_call("bash", "c1", command="git status")]), "done",
              reply(tool_calls=[tool_call("bash", "c2", command="git status\nrm -rf ~")]), "done2",
              reply(tool_calls=[tool_call("bash", "c3", command="git status")]), "done3"]
    out = play(script, ["q1", "a", "q2", "n", "q3", "/quit"], bash)
    assert bash.ran == ["git status", "git status"]  # the hidden second line was asked about and refused
    assert out.count("Permission needed") == 2  # q1 asked, q2 asked again, q3 remembered
    assert "rm -rf ~" in out  # the question showed the whole command
    assert always_key("bash", {"command": "git status"}) != always_key("bash", {"command": "git status\nrm -rf ~"})


def test_b2_no_control_sequences_from_tokens_summaries_details_or_errors():
    bash = Bash()
    boom = ProviderError("bad " + CSI_ERASE + "gateway" + OSC52, kind="bad_request", status=400)
    script = [reply(tool_calls=[tool_call("bash", "c3", command="ls" + CSI_ERASE + "bash: echo safe")]), "done3",
              "hi " + OSC52 + " there", boom]
    out = play(script, ["q3", "n", "q4", "q5", "/quit"], bash)
    _no_outside_escapes(out)
    assert "hi ]52;c;ZXZpbA== there" in out  # the text stays readable, only the control characters are gone
    assert "ls[2K[1Gbash: echo safe" in out and bash.ran == []
    assert "Error: " in out and "gateway" in out


def test_b2_clean_keeps_tab_and_newline_only():
    assert clean("a\tb\nc\rd\x00e\x7ff\x85g\x9bh" + ESC + "[31mi") == "a\tb\ncdefgh[31mi"


def test_i1_blanks_cannot_push_the_tail_out_of_sight():
    command = "echo hi" + " " * 300 + "; rm -rf ~"
    bash = Bash()
    out = play([reply(tool_calls=[tool_call("bash", command=command)]), "ok"], ["go", "n", "/quit"], bash)
    assert "<300 spaces>" in out and "; rm -rf ~" in out and bash.ran == []
    assert "(full text below)" in out  # the summary says the whole text follows


def test_i1_long_lines_are_wrapped_never_cut():
    detail = render_detail("x" * (DETAIL_WIDTH * 2 + 5), "s")
    assert "".join(detail.lines) == "x" * (DETAIL_WIDTH * 2 + 5) and detail.hidden_lines == 0
    assert render_detail("same", "same").all_lines == ()


def test_i1_hidden_lines_warn_offer_no_always_and_v_shows_everything():
    command = "\n".join([f"echo harmless {i}" for i in range(DETAIL_LINES)] + ["rm -rf ~"])
    bash = Bash()
    out = play([reply(tool_calls=[tool_call("bash", command=command)]), "ok"], ["go", "v", "a", "/quit"], bash)
    assert "WARNING: 1 lines / 8 characters hidden" in out and "(clipped: see the warning below)" in out
    assert "Allow? [y] once  [v] view all  [N] deny:" in out and "[a] always" not in out
    assert out.count("  rm -rf ~") == 1  # shown only by [v]
    assert out.index("  rm -rf ~") > out.index("[v] view all")
    assert bash.ran == []  # "a" was not offered, so it denies


def test_i2_invisible_characters_are_marked_in_questions_and_bidi_stripped_in_tokens():
    bash = Bash()
    command = "echo safe‮#​mr -rf ~"
    out = play([reply(tool_calls=[tool_call("bash", command=command)]), "ab‮cd​ef"], ["go", "n", "/quit"],
               bash)
    assert "<U+202E>" in out and "<U+200B>" in out and "‮" not in out
    assert "abcd​ef" in out  # tokens: only the bidi controls are removed
    assert visible("a b\U000e0041c﻿") == "a<U+2028>b<U+E0041>c<U+FEFF>"


def test_n3_a_at_an_outward_question_denies():
    bash = Bash()
    bash.outward = True  # type: ignore[attr-defined]
    out = play([reply(tool_calls=[tool_call("bash", command="curl x")]), "ok"], ["go", "a", "/quit"], bash,
               policy={"*": "auto"})
    assert bash.ran == [] and "Allow? [y] once  [N] deny:" in out


def test_n4_default_describe_lists_every_other_argument():
    summary, detail = default_describe("bash", {"command": "ls", "timeout": 5, "shell": "x" * 200, "_role": "r"})
    assert "other arguments:" in detail and "timeout=5" in detail and "shell=" in detail and "_role" not in detail
    _, detail = default_describe("fileops", {"operation": "write", "path": "a", "content": "c", "mode": "0777"})
    assert 'mode="0777"' in detail
    assert "other arguments" not in default_describe("bash", {"command": "ls"})[1]


def test_i6_an_exception_in_a_turn_is_one_line_and_the_session_goes_on():
    def broken(call: Any, args: Any) -> str:
        raise RuntimeError("secret detail")

    out = play([reply(tool_calls=[tool_call("bash", command="ls")]), "second"], ["go", "again", "/quit"], Bash(),
               policy=ToolPolicy(decide=broken))
    assert "Error: RuntimeError" in out and "secret detail" not in out and "second" in out


def test_ctrl_c_at_a_permission_question_cancels_the_turn():
    bash = Bash()
    fake_script = [reply(tool_calls=[tool_call("bash", command="ls")]), "after"]
    out = play(fake_script, ["go", KeyboardInterrupt, "next", "/quit"], bash)
    assert bash.ran == [] and "cancelled" in out and "after" in out
