# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7o (Opus audit of 0.5.0): option allow-lists (``only`` / ``subonly``), abbreviated long options,
input redirections, secret globs and recursion. Every command here must ask; the ``ALLOWED`` ones must still run."""

from __future__ import annotations

import pytest

from rex_tools.permissions import cmd_lists
from rex_tools.permissions.bash_policy import bash_verdict
from rex_tools.permissions.cmd_lists import Lists, parse
from rex_tools.permissions.secret_paths import glob_secret, secret_file

ASKS = [
    # abbreviation and bundling beat a `not` pattern, never an option allow-list
    "git grep --open=vim x", "git grep --open-f=sh x", "git grep --op=sh x", "git grep -O vim x", "git grep -nOvim x",
    "rg --pr=sh x src", "rg --pre sh x src", "rg --pre-glob=x y src", "rg -z x src", "rg --hostname-bin=x y src",
    "rg --hidden KEY src", "rg -uu KEY src", "rg -u KEY src", "rg -. x src", "rg --no-ignore x src", "rg -L x src",
    "git diff --out=x", "git diff --outp=x", "git log --ext=x", "git cat-file --filters HEAD:a", "git cat-file --fil HEAD:a",
    # heads that can write or run through an option or a second argument are not allowed at all
    "sort --compress=./x -S 64K big.txt", "sort --compress-prog=sh a", "sort -uo b a", "sort -o b a", "uniq a b",
    "uniq a .git/hooks/pre-commit", "xxd a b", "xxd -pr a b", "tree -fo b", "tree -o b", "jq -n env", "jq -n env.KEY",
    "date -us 2020", "date -s 2020", "file -C x",
    # input redirections are reads
    "cat < /etc/passwd", "cat < ../../x", "cat < ~/.bash_history", "wc -c < ~/.config/rex/x", "cat < .env", "cat <.env",
    # globs that could match a secret name, `..` and backup suffixes
    "cat .e*", "cat .[e]nv", "cat .en?", "head -n 999 .*", "cat .gi?/config", "git diff --no-index .e* x",
    "cat .git/hooks/../config", "cat src/../.env", "cat .env~", "cat .env.bak", "cat id_r?a", "ls .ss*/", "cat *.pe?",
    # recursion
    "grep -d recurse KEY .", "grep --directories=recurse KEY .", "grep --dir=recurse KEY .", "grep -rn KEY .",
    "cat *.py", "cat *",  # 7p: an unquoted glob asks (the shell would pick the files)
    "grep -r KEY", "rg KEY", "rg KEY .", "diff -Nr . empty", "diff -r . ../x", "diff --recursive . x",
]
ALLOWED = [
    "git grep -nI foo", "git grep -n foo src", "git grep -i -l foo -- src", "rg -in foo src", "rg --line-number foo src",
    "rg -C3 foo src", "rg -e foo -g '*.py' src", "git log --oneline -5", "git log --stat -p", "git diff --stat",
    "cat < README.md", "cat < /dev/null", "ls src/*.txt", "grep -n KEY README.md", "diff a b",
    "git cat-file -p HEAD", "git status", "ls -la",
]


@pytest.fixture(autouse=True)
def fresh_lists():
    cmd_lists.shipped.cache_clear()
    yield
    cmd_lists.shipped.cache_clear()


def _decision(command: str, tmp_path) -> str:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    for name in ("key.pem", "id_rsa.py"):  # 7q: globs and recursion are judged by the files they reach
        (ws / name).write_text("x\n", encoding="utf-8")
    return bash_verdict(command, "bash", cmd_lists.shipped(), str(ws)).decision


@pytest.mark.parametrize("command", ASKS)
def test_audit_strings_ask(tmp_path, command):
    assert _decision(command, tmp_path) in ("ask", "deny")


@pytest.mark.parametrize("command", ALLOWED)
def test_harmless_forms_still_run(tmp_path, command):
    assert _decision(command, tmp_path) == "allow"


def _lists(text: str) -> Lists:
    return Lists(parse(text, "t", False))


@pytest.mark.parametrize(("command", "ok"), [
    ("tool -a -b x", True), ("tool -ab x", True), ("tool -abc x", False), ("tool -n5 x", True), ("tool -A x", False),
    ("tool --color x", True), ("tool --color=auto x", True), ("tool --colo x", False), ("tool --color-all x", False),
    ("tool -a -- -z", True), ("tool - x", True), ("tool -- --evil", True), ("tool x --evil", False),
])
def test_only_is_an_exact_option_list(command, ok):
    from rex_tools.permissions.cmd_norm import normalise
    lists = _lists("tool only -a|-b|-n|--color\n")
    inv = next(c for c in normalise(command, ("posix",), ()).calls if c.head == "tool")
    assert lists.allows(inv) is ok


def test_only_keeps_the_letter_case_and_subonly_needs_its_word():
    from rex_tools.permissions.cmd_norm import normalise
    lists = _lists("git subonly grep|-o|-n\n")
    def run(text):
        return lists.allows(next(c for c in normalise(text, ("posix",), ()).calls if c.head == "git"))
    assert run("git log --evil") and run("git grep -on") and not run("git grep -O") and not run("git grep --evil")
    assert not run("git -C grep log --x") and not run("git --no-pager grep x")


def test_not_pattern_catches_abbreviations():
    from rex_tools.permissions.cmd_norm import normalise
    lists = _lists("git not --output*|--ext-diff\n")
    def run(text):
        return lists.allows(next(c for c in normalise(text, ("posix",), ()).calls if c.head == "git"))
    assert run("git log --oneline") and not run("git log --out=x") and not run("git log --ext=y") and not run("git log --output=x")


@pytest.mark.parametrize("pattern", [".e*", ".[e]nv", ".en?", ".*", ".gi?/config", "src/.e*", "id_r?a", "*.pe?", ".ss*/x", "cred*"])
def test_glob_that_could_match_a_secret(pattern):
    assert glob_secret(pattern)


@pytest.mark.parametrize("pattern", ["*", "*.py", "src/*.txt", "?", "*/*", "[a-z]*.md", "plain.txt", "docs/**"])
def test_harmless_globs_pass(pattern):
    assert not glob_secret(pattern)


def test_dot_star_matches_dotfiles_on_every_shell():
    assert glob_secret(".*", posix=False) and not glob_secret("*.py", posix=False)


@pytest.mark.parametrize("name", [".env~", ".env.bak", "id_rsa.old", ".npmrc~", "dir/.env.swp"])
def test_backup_copies_of_secrets_are_secret(name):
    assert secret_file(name)
