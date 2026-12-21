# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Step 7j: git file arguments stay inside the workspace; options that make git run a program are denied."""
from __future__ import annotations

import pytest

from rex_tools.git import _safe_files, path_escapes
from rex_tools.permissions.git_files import escaping_file
from rex_tools.permissions.vcs_remote import part_action


@pytest.mark.parametrize("raw", ["../x", "..\\x", "src/../../x", "/etc/passwd", "C:\\x", "~/x", "a\x00b", ".."])
def test_escaping_paths_are_refused(raw):
    assert path_escapes(raw)
    with pytest.raises(ValueError):
        _safe_files([raw])


@pytest.mark.parametrize("raw", ["a.txt", "src/a.py", "./a", "src/../a", "a..b", "dir/.hidden"])
def test_inside_paths_pass(raw):
    assert not path_escapes(raw) and _safe_files([raw]) == [raw]


def test_gate_helper_finds_the_first_escaping_entry():
    assert escaping_file({"files": ["ok", "../y"]}) == "../y"
    assert escaping_file({"files": "ok"}) is None and escaping_file({}) is None


@pytest.mark.parametrize("part", ["git diff --ext-diff", "git log -p --ext-diff", "git show --textconv HEAD",
                                  "git commit -n -m x", "git commit --no-verify -am x", "git commit -an -m x",
                                  "git diff --ext-diff=x", "git difftool", "git mergetool"])
def test_program_options_are_vcs_other(part):
    assert part_action(part) == "vcs.other"


@pytest.mark.parametrize("part", ["git diff", "git log -n 5", "git commit -m x", "git diff -- --ext-diff",
                                  "git status", "git commit -m n"])
def test_plain_local_git_stays_allowed(part):
    assert part_action(part) is None
