# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7r (Opus re-review of 7q): glob brackets that bash and Python read differently ask; rg reads hidden
files (ignore files may whitelist them); a ``~`` word other than ``~`` / ``~/...`` asks; ``..`` in a ``cd`` asks;
redirect read targets (``<``, ``<>``) are joined with the folder ``cd`` led to; a link inside a walked folder that
leads to a secret asks; the glob expansion has an entry tick."""

from __future__ import annotations

import pytest
from test_bash_disk import _decision, _link, _tree

from rex_tools.permissions import bash_disk
from rex_tools.permissions.cmd_lists import shipped
from rex_tools.permissions.cmd_norm import normalise
from rex_tools.permissions.hard_deny import dialects


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "w").mkdir()
    root = _tree(tmp_path / "w", False)
    for folder in ("a", "keys", "rgws", "lnk"):
        (root / folder).mkdir()
    for name in ("a/id_rsa", "keys/id_rsa", "rgws/.env", "rgws/f.py"):
        (root / name).write_text("x\n", encoding="utf-8")
    (root / "rgws" / ".ignore").write_text("!.env\n!.git\n", encoding="utf-8")
    (root / "lnk" / "plain.txt").write_text("x\n", encoding="utf-8")
    return root


BRACKETS = [
    "cat a/[^x]d_rsa", "cat < a/[^x]d_rsa", "cat [^x]*/*", "cat a/[[:alpha:]]d_rsa", "cat k[[:alpha:]]ys/i?_rsa",
    "cat a/[[=i=]]d_rsa", "cat a/[[.i.]]d_rsa", "git diff -- '[^x]/*'", "git diff -- 'a/[[:alpha:]]d_rsa'", "cat <> a/[^x]d_rsa",
    "head a/[^q]d_rsa",
]
TILDES = ["cat ~+/../a.txt", "cat ~+/a/*", "cat ~-/../a.txt", "cat ~root/x", "cat ~1/a.txt", "cat < ~+/a.txt",
          "cat --file=~+/a.txt", "head ~+", "cat ~-"]
CD_DOTS = ["cd src/.. && cat a.txt", "cd docs/../src && cat a.py", "cd a/.. ; cat *", "cd src/../.. && cat *",
           "cd l/../.. && cat *", "cd a/up/.. && cat *", "cd .. && cat a.txt"]
RG = ["rg TODO rgws", "rg -n TODO rgws", "rg -l TODO rgws/.", "cd rgws && rg TODO", "rg --files-with-matches TODO rgws"]


@pytest.mark.parametrize("command", BRACKETS)
def test_odd_brackets_ask(ws, command):
    assert _decision(command, ws) == "ask", command


def test_a_plain_bracket_and_a_negation_with_a_bang_still_work(ws):
    for command in ("cat [ab].py", "cat s[r]c/a.py", "wc -l src/[ab].py"):
        assert _decision(command, ws) == "allow", command


@pytest.mark.parametrize("command", TILDES)
def test_tilde_forms_ask(ws, command):
    assert _decision(command, ws) == "ask", command


def test_git_revisions_and_a_plain_tilde_keep_working(ws):
    assert _decision("git diff HEAD~1 HEAD", ws) == "allow"
    assert _decision("git log -1 HEAD~2", ws) == "allow"


@pytest.mark.parametrize("command", CD_DOTS)
def test_cd_with_dotdot_asks(ws, command):
    assert _decision(command, ws) == "ask", command


def test_cd_without_dotdot_is_still_followed(ws):
    assert _decision("cd src && cat a.py", ws) == "allow"
    assert _decision("cd src/ && cat b.py", ws) == "allow"
    assert _decision("cd . && cat a.txt", ws) == "allow"


@pytest.mark.parametrize("command", RG)
def test_rg_reads_hidden_files_so_a_whitelist_in_an_ignore_file_asks(ws, command):
    assert _decision(command, ws) == "ask", command


def test_rg_in_a_folder_without_hidden_things_stays_allowed(ws):
    assert _decision("rg TODO src", ws) == "allow"
    assert _decision("cd src && rg TODO a.py", ws) == "allow"


def test_a_redirect_read_is_joined_with_the_folder_cd_led_to(ws):
    _link(ws / "lnk" / "jd", ws / ".git")
    assert _decision("cat < lnk/plain.txt", ws) == "allow"
    assert _decision("cd lnk && cat < plain.txt", ws) == "allow"
    for command in ("cd lnk && cat < jd/config", "cd lnk; cat < jd/config", "(cd lnk; cat <jd/config)",
                    "cd lnk && cat <> jd/config", "cd lnk && cat < jd/c*"):
        assert _decision(command, ws) == "ask", command


def test_a_redirect_read_through_a_link_without_cd_still_asks(ws):
    _link(ws / "lnk" / "jd", ws / ".git")
    assert _decision("cat < lnk/jd/config", ws) == "ask"


def test_the_read_write_redirect_is_parsed_as_a_read_and_a_write(ws):
    norm = normalise("cat <> notes.txt", dialects("bash"), shipped().known)
    assert "notes.txt" in norm.reads and "notes.txt" in norm.writes
    assert _decision("cat <> notes.txt", ws) == "ask"


def test_a_link_to_a_secret_inside_a_walked_folder_asks(ws):
    _link(ws / "src" / "lk", ws / ".git")
    assert _decision("grep -rn x src", ws) == "ask"
    assert _decision("rg x src", ws) == "ask"


def test_the_glob_expansion_is_capped(ws, monkeypatch):
    assert _decision("cat *.py", ws) == "allow"
    monkeypatch.setattr(bash_disk, "CAP_ENTRIES", 1)
    assert _decision("cat *.py", ws) == "ask"
