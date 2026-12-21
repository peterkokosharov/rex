# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7s (Opus re-review of 7r): ``**``, glob qualifiers ``*(.)``, ``=cmd`` and ``^`` globs ask on every shell;
a shell that is not bash (zsh, ksh, fish, csh, an unknown name) asks on every unquoted glob; the shell kind comes from
the recorded shell path; a drive-relative ``C:x`` asks."""

from __future__ import annotations

import pytest
from test_bash_disk import _decision, _tree

from rex_tools.permissions import hard_deny
from rex_tools.permissions.shell_globs import glob_problem


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "w").mkdir()
    root = _tree(tmp_path / "w", False)
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "id_rsa").write_text("x\n", encoding="utf-8")
    return root


STARS = ["cat **/*", "head **/*", "grep KEY **/*", "wc -c **/*", "cat **/*(.)", "cat a/**/x*", "cat < **/x",
         "git log -- **/x", "git diff -- a/**", "cat *(.)", "cat *.py(N)", "cat =ls", "cat ^a.py*", "cat ?(.)", "cat [a](.)"]


@pytest.mark.parametrize("shell", ["bash", "sh", "zsh", "ksh", "fish"])
@pytest.mark.parametrize("command", STARS)
def test_double_star_qualifier_and_zsh_forms_ask_on_every_shell(ws, command, shell):
    assert _decision(command, ws, shell) == "ask", (command, shell)


def test_quoted_forms_are_not_judged_by_this_rule(ws):
    for command in ("cat 'a/**/x'", 'cat "**/*"', "grep 'a*(b)' a.txt", "cat a.py", "git log ^main", "cat a=b"):
        assert glob_problem(command, "bash") is None, command


@pytest.mark.parametrize("shell", ["zsh", "ksh", "fish", "csh"])
def test_a_non_bash_shell_asks_on_every_unquoted_glob(ws, shell):
    assert _decision("cat src/*.py", ws, shell) == "ask"
    assert _decision("cat src/[ab].py", ws, shell) == "ask"
    assert _decision("cat src/a.py", ws, shell) == "allow"
    assert _decision("grep 'a*' src/a.py", ws, shell) == "allow"


def test_bash_and_sh_keep_plain_globs(ws):
    for shell in ("bash", "sh"):
        assert _decision("cat src/*.py", ws, shell) == "allow"


@pytest.mark.parametrize("command", ["cat C:x", "cat C:a/b", "head < D:x", "cat --file=C:x"])
def test_drive_relative_paths_ask(ws, command):
    assert _decision(command, ws) == "ask", command


class Cfg(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


@pytest.mark.parametrize("path,kind", [
    ("/bin/zsh", "zsh"), ("/bin/bash", "bash"), ("/bin/sh", "sh"), ("/usr/bin/dash", "sh"), ("/usr/bin/ksh93", "ksh"),
    ("/usr/bin/fish", "fish"), ("/opt/odd/shell", "ksh"), ("C:/Program Files/Git/bin/bash.exe", "bash"),
    ("/bin/mksh", "ksh"), ("/bin/zsh-5.9", "zsh")])
def test_shell_kind_comes_from_the_recorded_path(path, kind):
    cfg = Cfg({"cli.unsafe_local_tools": True, "tools.shell": "bash", "tools.shell_path": path})
    assert hard_deny.shell_kind(cfg) == kind


def test_shell_kind_without_a_path_stays_bash():
    assert hard_deny.shell_kind(Cfg({"cli.unsafe_local_tools": True, "tools.shell": "bash"})) == "bash"
