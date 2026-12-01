# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""A multi-line paste is ONE prompt (``rexlib.cli.paste_input``), simulated for the two terminals the owner uses:

- Windows Terminal: bracketed paste markers (ESC[200~ ... ESC[201~) around the pasted text;
- the IntelliJ terminal on Windows: no markers reach the app, the lines just arrive together (timing fallback).

A real terminal is replaced by a queue of lines: ``read`` pops the next line, ``ready`` says whether one is waiting.
"""

from __future__ import annotations

import io

from rexlib import GatewayConfig, GatewayOptions, cli, detect_container
from rexlib.cli import paste
from rexlib.testing import FakeProvider

DIR_LISTING = [f"12/01/2026  09:{i:02d}    <DIR>          folder{i}" for i in range(20)]


class FakeTerminal:
    """Lines waiting on the terminal; ``read`` takes the next one (blocking = the test fails with EOFError)."""

    def __init__(self, lines, *, tty=True, vt=True):
        self.vt = vt
        self.queue = list(lines)
        self.prompts: list[str] = []
        self.out = io.StringIO()
        self.tty = tty

    def read(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.queue:
            raise EOFError
        return self.queue.pop(0)

    def ready(self, wait: float) -> bool:
        return bool(self.queue)

    def call(self) -> str:
        return paste.paste_input("rex> ", read=self.read, ready=self.ready, tty=lambda: self.tty, out=self.out,
                                 vt=self.vt)


def test_windows_terminal_bracketed_paste_is_one_prompt():
    lines = list(DIR_LISTING)
    lines[0] = paste.START + lines[0]
    lines[-1] = lines[-1] + paste.END
    term = FakeTerminal(lines + ["next typed line"])
    got = term.call()
    assert got == "\n".join(DIR_LISTING) and "\x1b" not in got
    assert term.queue == ["next typed line"]  # nothing beyond the paste was taken
    assert paste.ENABLE in term.out.getvalue()  # asked for, where escapes are understood


def test_intellij_terminal_without_markers_is_one_prompt_by_timing():
    term = FakeTerminal(DIR_LISTING)
    assert term.call() == "\n".join(DIR_LISTING)
    assert term.queue == []


def test_a_typed_line_stays_one_line_and_the_next_is_a_new_prompt():
    class Typed(FakeTerminal):
        def ready(self, wait):  # a person needs far longer than the settle time: nothing is waiting
            return False
    term = Typed(["first", "second"])
    assert term.call() == "first" and term.call() == "second"


def test_the_settle_time_is_a_few_milliseconds():
    assert paste.SETTLE <= 0.05


def test_without_a_terminal_a_pipe_is_read_line_by_line():
    term = FakeTerminal(["one", "two"], tty=False)
    assert term.call() == "one" and term.queue == ["two"]
    assert term.out.getvalue() == ""  # no escape sequences into a pipe


def test_eof_in_the_middle_of_a_marked_paste_returns_what_came():
    term = FakeTerminal([paste.START + "a", "b"])  # the end marker never came
    assert term.call() == "a\nb"


def test_stray_end_marker_is_removed():
    term = FakeTerminal(["x" + paste.END])
    assert term.call() == "x"


def test_a_multi_line_paste_is_shown_collapsed_like_claude_code():
    term = FakeTerminal(DIR_LISTING)
    got = term.call()
    shown = term.out.getvalue()
    assert got == "\n".join(DIR_LISTING)  # sent whole
    assert "rex> " in shown and "[Pasted text +20 lines]" in shown
    assert "\x1b[20A" in shown and "\x1b[J" in shown  # the 20 echoed rows are erased first
    assert "folder5" not in shown  # the text itself is never printed again


def test_a_long_pasted_line_counts_every_row_it_wrapped_over(monkeypatch):
    monkeypatch.setattr(paste.shutil, "get_terminal_size", lambda fallback=None: __import__("os").terminal_size((40, 24)))
    term = FakeTerminal(["x" * 100, "short"])
    term.call()
    assert "\x1b[4A" in term.out.getvalue()  # 105 chars with the prompt = 3 rows, plus 1


def test_one_line_is_not_collapsed_and_a_dumb_terminal_gets_no_escapes():
    one = FakeTerminal(["hello"])
    assert one.call() == "hello" and "Pasted" not in one.out.getvalue()
    dumb = FakeTerminal(DIR_LISTING, vt=False)
    assert dumb.call() == "\n".join(DIR_LISTING) and dumb.out.getvalue() == ""


def test_the_workflow_sends_a_pasted_listing_as_one_user_message():
    term = FakeTerminal(DIR_LISTING)
    feed = iter([term.call, None])  # first prompt: the paste; then EOF

    def input_fn(prompt: str) -> str:
        step = next(feed)
        if step is None:
            raise EOFError
        return step()
    out = io.StringIO()
    fake = FakeProvider(["got it"])
    config = GatewayConfig.from_dict({"models": {"a": {"provider": "fake", "price": {"in": 1.0, "out": 1.0}}},
                                      "classes": {"main": ["a"]}})
    container = detect_container(channel="cli", interactive=False, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=input_fn, output=out,
                          gateway_options=GatewayOptions(providers={"a": fake}, env={}), policy={"*": "auto"})
    assert cli.workflow(config, container, tools=[], options=opts) == 0
    users = [m for m in fake.requests[0].messages if m["role"] == "user"]
    assert len(fake.requests) == 1 and users[-1]["content"] == "\n".join(DIR_LISTING)


def test_rex_rt_uses_the_paste_aware_prompt_and_says_rex():
    from ai_runtime_rex.rt.parts import options
    opts = options()
    assert opts.input_fn.func is paste.paste_input and opts.prompt == "rex> "
