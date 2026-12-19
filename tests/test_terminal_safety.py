# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
"""The REPL never leaves the user's terminal broken (staircase / overwritten lines on Linux).

Streamed model text is append-only and free of escape sequences and bare CRs, even when a sequence is
split across chunks; every turn ends with a newline (and a colour reset); termios is restored after each
command; child processes never get the terminal; a closed stdout pipe ends quietly.
"""

from __future__ import annotations

import io
import re
import subprocess
import types

import pytest

from ai_runtime_rex.core.cli import ansi, render, tty
from ai_runtime_rex.core.cli.readline import readline_prompt
from ai_runtime_rex.core.cli.render import Renderer, TerminalText, terminal_safe

SGR = re.compile(r"\x1b\[[0-9;]*m")


def _visible_controls(text: str) -> str:
    """What is left after removing our own colour codes, newlines and tabs: must be nothing."""
    rest = SGR.sub("", text)
    return "".join(ch for ch in rest if (ord(ch) < 32 and ch not in "\n\t") or 0x7F <= ord(ch) <= 0x9F)


def _feed_all(chunks: list[str]) -> str:
    t = TerminalText()
    return "".join(t.feed(c) for c in chunks) + t.flush()


# --- TerminalText: chunked input -------------------------------------------------------------------

@pytest.mark.parametrize("chunks,expected", [
    (["ab\x1b[2", "Kcd"], "abcd"),                     # CSI erase-line split across chunks
    (["ab\x1b", "[31mcd\x1b[0m"], "abcd"),             # ESC alone at the end of a chunk
    (["x\x1b]0;tit", "le\x07y"], "xy"),                # OSC window title, BEL-terminated, split
    (["x\x1b]8;;http://a\x1b", "\\y"], "xy"),           # OSC 8 hyperlink, ST split between ESC and backslash
    (["one\r", "\ntwo"], "one\ntwo"),                  # CRLF split: one newline, not two
    (["one\r", "two"], "one\ntwo"),                    # bare CR split: never overwrite the line
    (["a\rb\rc"], "a\nb\nc"),
    (["end\r"], "end\n"),                              # held CR at the end becomes a newline
    (["a\x08\x07\x00b\x9bc"], "abc"),                  # backspace, bell, NUL, C1 CSI dropped
    (["\x1b[?1049h\x1b[2J\x1b[Hhi\x1b[?25l"], "hi"),   # alternate screen, clear, home, hide cursor
    (["\x1b(Bok\x1bc"], "ok"),                          # charset switch, full reset
    (["\x1b[2"], ""),                                  # incomplete at end of stream: dropped
])
def test_terminal_text_chunks(chunks, expected):
    assert _feed_all(chunks) == expected


def test_terminal_text_byte_by_byte_matches_whole():
    text = "Hi \x1b[1mbold\x1b[0m \x1b]0;t\x07wörld 🦖\r\nnext\rline\x1b[2K\tend"
    whole = terminal_safe(text)
    assert _feed_all(list(text)) == whole
    assert whole == "Hi bold wörld 🦖\nnext\nline\tend"


def test_terminal_text_keeps_unicode_split_across_chunks():
    # The client decodes UTF-8 per SSE line; chunks are str, so a split never cuts a code point.
    assert _feed_all(["ж", "ив", "🦖", "́"]) == "жив🦖́"


def test_terminal_text_keeps_long_lines_unchanged():
    line = "x" * 1000
    assert _feed_all([line[:333], line[333:]]) == line


def test_runaway_escape_is_not_held_forever():
    t = TerminalText()
    t.feed("\x1b]" + "a" * (render.MAX_PENDING + 10))
    assert t.feed("visible") == "visible"


# --- Renderer: streaming path ----------------------------------------------------------------------

@pytest.fixture(params=[False, True], ids=["no-color", "color"])
def color(request, monkeypatch):
    monkeypatch.setattr(ansi, "COLOR", request.param)
    return request.param


def test_stream_with_split_codes_and_tool_mid_stream(color):
    out = io.StringIO()
    r = Renderer(stream=out)
    for tok in ["Look", "ing \x1b[2", "K\r", "now", "\x1b"]:
        r.on_token(tok)
    r.on_tool_start("bash", {"command": "ls\r\n-la \x1b[31m"})
    before_tool = SGR.sub("", out.getvalue().split("•")[0])
    assert before_tool == "Looking \nnow\n"  # line finished before the tool line
    r.on_tool_end(types.SimpleNamespace(success=False, error="bash: line 1: echo: write error: Broken pipe\r\x1b[2K"))
    for tok in ["Done", " \x1b]0;x", "\x07ok"]:
        r.on_token(tok)
    r.final("Done ok")
    text = out.getvalue()
    assert "\r" not in text
    assert _visible_controls(text) == ""
    assert "\x1b[2K" not in text and "\x1b]" not in text
    assert text.endswith("\n" + ansi.RESET) if color else text.endswith("\n")
    if color:
        # every colour opened by the renderer is closed
        assert text.count("\x1b[0m") >= len([m for m in SGR.findall(text) if m != "\x1b[0m"])


def test_final_after_partial_line_ends_with_newline(color):
    out = io.StringIO()
    r = Renderer(stream=out)
    r.on_token("no newline at the end")
    r.final("no newline at the end")
    assert SGR.sub("", out.getvalue()) == "no newline at the end\n"


def test_interrupt_mid_stream_finishes_the_line(color):
    out = io.StringIO()
    r = Renderer(stream=out)
    r.on_token("half a sent\x1b[")
    r.error("interrupted")
    plain = SGR.sub("", out.getvalue())
    assert plain == "half a sent\nerror: interrupted\n"


def test_verbose_tool_output_is_cleaned(color):
    out = io.StringIO()
    Renderer(stream=out, verbose=True).on_tool_end(types.SimpleNamespace(success=True, result="a\rb\x1b[Hc"))
    assert "\r" not in out.getvalue() and _visible_controls(out.getvalue()) == ""


def test_ansi_has_no_line_rewrite_helpers():
    assert not hasattr(ansi, "clear_line")
    assert ansi.RESET == "\x1b[0m"


# --- REPL end to end (streaming chat) --------------------------------------------------------------

def test_repl_streamed_chat_leaves_clean_terminal(monkeypatch, tmp_path):
    import runtime.__main__ as cli
    from ai_runtime_rex.runtime.envconfig import env_config
    from ai_runtime_rex.core.llm.client import ChatCompletionChunk

    class Llm:
        default_model = "m"

        def chat_completion(self, **kw):
            parts = ["Hel", "lo \x1b[2", "K\r", "wor", "ld\x1b]0;t", "\x07"]
            chunks = [ChatCompletionChunk(choices=[{"delta": {"content": p}, "finish_reason": None}]) for p in parts]
            chunks.append(ChatCompletionChunk(choices=[{"delta": {}, "finish_reason": "stop"}]))
            return iter(chunks)

    monkeypatch.chdir(tmp_path)
    cfg = env_config(port=1, timeout=60)
    cfg.set("cli.unsafe_local_tools", True)
    registry = cli.CommandRegistry()
    cli.register_core_commands(registry, cfg)
    monkeypatch.setattr(cli, "_ASKER", None)
    from ai_runtime_rex.core.agent import create_agent_loop
    loop = create_agent_loop(cfg)
    loop.llm = Llm()
    monkeypatch.setattr(cli, "_REPL_LOOP", loop)
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    registry.execute("chat", {"prompt": "hi"})
    text = out.getvalue()
    assert "Hello \nworld" in SGR.sub("", text)
    assert "\r" not in text and _visible_controls(text) == ""
    assert SGR.sub("", text).endswith("\n")


def test_repl_restores_terminal_after_every_command(monkeypatch):
    import runtime.__main__ as cli
    calls = []

    class Iface:
        lines = ["", "/nosuchcommand"]

        def read(self, prompt):
            if not self.lines:
                raise EOFError
            return self.lines.pop(0)

    registry = cli.CommandRegistry()
    monkeypatch.setattr("sys.stdout", io.StringIO())
    assert cli._repl_loop(Iface(), registry, None, ansi, lambda: calls.append(1)) == 0
    assert len(calls) == 3  # before each of the three prompts (two lines, then EOF)


# --- termios snapshot / restore --------------------------------------------------------------------

class _FakeTermios:
    TCSADRAIN = 1

    class error(Exception):
        pass

    def __init__(self):
        self.state = ["cooked", "onlcr"]
        self.set_calls = []

    def tcgetattr(self, fd):
        return list(self.state)

    def tcsetattr(self, fd, when, attrs):
        self.set_calls.append((fd, when, attrs))
        self.state = list(attrs)


class _Stream:
    def fileno(self):
        return 7


def test_snapshot_restores_saved_attributes(monkeypatch):
    fake = _FakeTermios()
    monkeypatch.setattr(tty.os, "isatty", lambda fd: fd == 7)
    restore = tty.snapshot(_Stream(), termios_mod=fake)
    fake.state = ["raw", "-opost"]  # a child left the terminal raw
    restore()
    assert fake.state == ["cooked", "onlcr"]
    assert fake.set_calls == [(7, fake.TCSADRAIN, ["cooked", "onlcr"])]


def test_snapshot_is_noop_without_a_terminal(monkeypatch):
    fake = _FakeTermios()
    monkeypatch.setattr(tty.os, "isatty", lambda fd: False)
    tty.snapshot(_Stream(), termios_mod=fake)()
    assert fake.set_calls == []
    tty.snapshot(io.StringIO(), termios_mod=fake)()  # no fileno
    assert fake.set_calls == []


def test_restore_swallows_termios_errors(monkeypatch):
    fake = _FakeTermios()
    monkeypatch.setattr(tty.os, "isatty", lambda fd: True)
    restore = tty.snapshot(_Stream(), termios_mod=fake)

    def boom(*a):
        raise fake.error("gone")
    fake.tcsetattr = boom
    restore()  # no exception


# --- readline prompt -------------------------------------------------------------------------------

def test_readline_prompt_marks_colour_codes_invisible():
    p = "\x1b[36mai-rex\x1b[0m\x1b[90m › \x1b[0m"
    assert readline_prompt(p, gnu=True) == "\x01\x1b[36m\x02ai-rex\x01\x1b[0m\x02\x01\x1b[90m\x02 › \x01\x1b[0m\x02"
    assert readline_prompt(p, gnu=False) == p
    assert readline_prompt("plain > ", gnu=True) == "plain > "


# --- child processes never get the terminal --------------------------------------------------------

def test_posix_shell_command_is_non_interactive(monkeypatch):
    from ai_runtime_rex.core.tools import bash
    monkeypatch.setattr(bash.os, "name", "posix")
    for kind in ("sh", "bash", "zsh", "ksh"):
        argv = bash.Shell(kind, f"/bin/{kind}", kind).command_line("echo hi", {})
        assert argv == [f"/bin/{kind}", "-c", "echo hi"]
        assert "-i" not in argv and "-l" not in argv


def test_posix_children_get_their_own_session(monkeypatch):
    from ai_runtime_rex.core import procutil
    monkeypatch.setattr(procutil.os, "name", "posix")
    assert procutil.popen_group_kwargs() == {"start_new_session": True}


def test_run_tree_spawns_with_empty_stdin(monkeypatch):
    from ai_runtime_rex.core.tools import bash
    seen = {}

    class Proc:
        pid = 1
        stdout = io.BytesIO(b"")
        stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return 0

    def popen(argv, **kw):
        seen.update(kw)
        return Proc()
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bash, "DRAIN_SECONDS", 0.01)
    monkeypatch.setattr(bash._WinJob, "create", classmethod(lambda cls: None))
    bash.run_tree(["x"], cwd=".", env={}, timeout=5)
    assert seen["stdin"] is subprocess.DEVNULL
    assert seen["stdout"] is subprocess.PIPE and seen["stderr"] is subprocess.PIPE
    assert "start_new_session" in seen or "creationflags" in seen


def test_git_tool_children_get_empty_stdin(monkeypatch, tmp_path):
    from ai_runtime_rex.core.tools import git
    seen = []

    def run(args, **kw):
        seen.append(kw.get("stdin"))
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
    monkeypatch.setattr(subprocess, "run", run)
    git.repo_filter_overrides("git", tmp_path, {})
    assert seen and all(s is subprocess.DEVNULL for s in seen)


# --- closed stdout pipe ----------------------------------------------------------------------------

def test_broken_pipe_exits_quietly(monkeypatch):
    import runtime.__main__ as cli
    quiet = []

    def boom():
        raise BrokenPipeError(32, "Broken pipe")
    monkeypatch.setattr(cli, "_main", boom)
    monkeypatch.setattr(cli, "quiet_broken_pipe", lambda stream=None: quiet.append(1))
    assert cli.main() == 141
    assert quiet == [1]


def test_quiet_broken_pipe_tolerates_streams_without_fd():
    import runtime.__main__ as cli
    cli.quiet_broken_pipe(io.StringIO())  # no exception


def test_escape_end_edge_cases():
    # Characterisation (Sonar pass, before/after the _escape_end split).
    from ai_runtime_rex.core.cli.render import _escape_end
    assert _escape_end("\x1b", 0) is None
    assert _escape_end("\x1b[12;3m", 0) == 7
    assert _escape_end("\x1b[12\x01x", 0) == 4  # malformed CSI: stops before the odd character
    assert _escape_end("\x1b[12", 0) is None
    assert _escape_end("\x1b]0;title\x07rest", 0) == 10
    assert _escape_end("\x1b]0;t\x1b\\", 0) == 7
    assert _escape_end("\x1b]0;t\x1b", 0) is None
    assert _escape_end("\x1b]0;t\x1bx\x07", 0) == 8
    assert _escape_end("\x1b(B", 0) == 3
    assert _escape_end("\x1b( ", 0) is None
    assert _escape_end("ab\x1bc", 2) == 4
