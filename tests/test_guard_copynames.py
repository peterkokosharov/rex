# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Name rules of the guard copy mode: every rule of design section 3, one case each."""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.guard.copynames import case_collisions, check_member_name, has_git_component

GOOD = ["a.txt", "src/b.py", "dir/sub/file.name.tar.gz", ".gitignore", ".github/workflows/ci.yml", "gitlab.txt",
        "docs/git-notes.md", "x/.gitattributes", "ümlaut/ñ.txt", "a b/c d.txt"]

BAD = [
    ("", "empty"),
    ("/etc/passwd", "absolute"),
    ("C:/x", "absolute"),
    ("..", "component"),
    ("a/../b", "component"),
    ("a/./b", "component"),
    ("a//b", "component"),
    ("a\\b", "backslash"),
    ("a/b:stream", "colon"),
    ("a\x00b", "control"),
    ("a\nb", "control"),
    ("bad\udcffname", "UTF-8"),
    ("trailing.", "dot or space"),
    ("trailing ", "dot or space"),
    ("dir./x", "dot or space"),
    ("CON", "reserved"),
    ("nul.txt", "reserved"),
    ("src/COM1", "reserved"),
    ("lpt9.log", "reserved"),
    ("PROGRA~1/x", "short-name"),
    ("a~1.txt", "short-name"),
    (".git", ".git"),
    (".GIT/config", ".git"),
    (".Git/hooks/pre-commit", ".git"),
    ("a/.git/config", ".git"),
    ("a/.GIT/commondir", ".git"),
    (".git.", ".git"),
    ("GIT~1/config", ".git"),
    (".g\u200bit/config", "invisible"),
    ("\uff0egit/config", ".git"),
]


@pytest.mark.parametrize("name", GOOD)
def test_good_names_pass(name):
    assert check_member_name(name) is None


@pytest.mark.parametrize("name,word", BAD)
def test_bad_names_are_refused_with_a_reason(name, word):
    reason = check_member_name(name)
    assert reason is not None
    assert word.lower() in reason.lower()


def test_non_string_is_refused():
    assert check_member_name(None) is not None  # type: ignore[arg-type]


@pytest.mark.parametrize("path", [".git", ".GIT/x", "a/.Git/y", ".git /x", ".git./x", "git~1/x"])
def test_git_spellings_are_found(path):
    assert has_git_component(path)


@pytest.mark.parametrize("path", [".gitignore", "a/.github/x", "gitfile", "src/git~notes"])
def test_git_look_alikes_are_not_git(path):
    assert not has_git_component(path)


def test_case_collisions_name_the_later_one():
    assert case_collisions(["Readme.md", "src/a.py", "README.MD", "SRC/A.py", "other"]) == {
        "README.MD": "Readme.md", "SRC/A.py": "src/a.py"}


def test_same_name_twice_is_not_a_collision():
    assert case_collisions(["a", "a"]) == {}
