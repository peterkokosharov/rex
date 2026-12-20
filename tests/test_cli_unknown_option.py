# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Flag typos fail fast: a bare ``-`` or an unknown option gets "unknown option ...; did you mean ...?" and exit 2."""

from __future__ import annotations

from ai_runtime_rex.core.agent.cli_hints import unknown_option_error
from runtime import __main__ as rt_main
from runtime.cli_args import create_parser


def _err(*argv):
    return unknown_option_error(list(argv), create_parser())


def test_bare_dash_before_a_model_alias_hints_at_dash_m():
    assert _err("-", "nemotron-ultra") == "unknown option '-'; did you mean -m MODEL?"
    assert _err("-q", "-", "x") == "unknown option '-'; did you mean -m MODEL?"


def test_dash_is_fine_as_the_value_of_f_and_o_and_after_double_dash():
    assert _err("-f", "-", "-o", "-") is None
    assert _err("--input-file=-", "--output", "-") is None
    assert _err("--", "-", "-x") is None


def test_unknown_long_option_suggests_the_nearest():
    assert _err("--modle", "x") == "unknown option '--modle'; did you mean --model?"
    assert _err("--contxt", "5") == "unknown option '--contxt'; did you mean --context?"
    assert _err("--zzzzzz") == "unknown option '--zzzzzz' (see --help)"


def test_unknown_short_option_and_accepted_prefix():
    assert _err("-x").startswith("unknown option '-x'")
    assert _err("--non-interactiv") is None  # an abbreviation argparse accepts


def test_valid_command_lines_pass():
    ok = [["-m", "haiku", "--no-tools", "-f", "in.txt", "-o", "out.md"], ["-vv", "hello world"], ["-mhaiku", "-q"],
          ["--model=sonnet", "say", "-5"], ["a prompt with - dash"], ["--timeout", "600"], []]
    for argv in ok:
        assert _err(*argv) is None, argv


def test_main_exits_2_with_the_message_on_stderr(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["ai-rex", "-", "nemotron-ultra"])
    assert rt_main.main() == 2
    assert "unknown option '-'; did you mean -m MODEL?" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", ["ai-rex", "--modle", "x"])
    assert rt_main.main() == 2
    assert "did you mean --model?" in capsys.readouterr().err


def test_a_bare_dash_inside_the_prompt_is_a_word_as_argparse_has_it():
    assert _err("a", "-", "b") is None
    assert _err("-q", "write", "a", "-", "b") is None
    assert create_parser().parse_args(["a", "-", "b"]).prompt == ["a", "-", "b"]
    assert _err("a", "--modle", "x") == "unknown option '--modle'; did you mean --model?"  # real typos still caught


def test_a_weak_guess_is_not_suggested():
    assert _err("--prompt", "x") == "unknown option '--prompt' (see --help)"
