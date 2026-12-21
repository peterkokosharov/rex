# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7q (Opus re-review of 7p): globs and recursive targets are checked against the real files from the
effective working folder (``cd`` aware); ``printf -v``, 8.3 short names, symlinks, the abbreviated ``grep -d``; "always"
keeps the shipped option rules. Clean folders stay allowed (the 7p false positives)."""

from __future__ import annotations

import sys

import pytest

from rex_tools.bash import run_tree
from rex_tools.permissions import bash_disk
from rex_tools.permissions.bash_policy import bash_verdict
from rex_tools.permissions.cmd_lists import Lists, shipped
from rex_tools.permissions.cmd_norm import normalise


def _tree(root, secrets):
    for folder in ("src", "docs", "bin", ".git"):
        (root / folder).mkdir()
    names = ["a.txt", "README.md", "a.py", "src/a.py", "src/b.py", "docs/a.md", ".git/config", "bin/ls"]
    for name in names + (["src/.env", "src/id_rsa", "key.pem", "id_ed25519"] if secrets else []):
        (root / name).write_text("x\n", encoding="utf-8")
    return root


@pytest.fixture
def dirty(tmp_path):
    (tmp_path / "dirty").mkdir()
    return _tree(tmp_path / "dirty", True)


@pytest.fixture
def clean(tmp_path):
    (tmp_path / "clean").mkdir()
    return _tree(tmp_path / "clean", False)


def _link(link, target):
    """A folder link: a symlink, on Windows without that right a junction. Skips the test when neither works."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, OSError):
            pytest.skip("no links here")


def _decision(command, ws, shell="bash"):
    return bash_verdict(command, shell, shipped(), str(ws)).decision


ASKS = [
    # must-fix 1: grep -d with anything but read / skip means recursion (abbreviations too)
    "grep -d rec KEY src", "grep -drec KEY src", "grep --directories=rec KEY src", "grep --directories rec KEY src",
    "grep --dir=rec KEY src", "grep --direc=rec KEY src", "grep -dskip -d rec KEY src", "grep -d recurse KEY src",
    "grep --dere KEY src", "grep -R KEY src",
    # must-fix 2: printf -v sets a variable (PATH ...)
    "printf -v PATH %s bin; ls", "printf -vPATH %s bin; ls", "printf -vPATH bin; ls", "printf -v 'PATH' bin; ls",
    "printf -v PATH %s bin && git status", "printf -v IFS %s x",
    # must-fix 3: cd tracked, joined with later relative paths; a secret folder is never entered
    "cd .git && cat config", "cd .git; cat config", "cd .git/ && head config", "cd src/../.git && cat config",
    "cd docs && cat ../.git/config", "cd src && cat .env", "cd src && cat id_rsa", "cd src && cat *", "cd src && rg KEY",
    "cd src && grep -r KEY .", "cd src; cd ..; cat src/.env", "(cd src; cat .env)", "cd src | cat .env",
    # must-fix 4: Windows 8.3 short names, every OS
    "cat src/ENV~1", "cat ID_ED2~1", "cat GIT~1/config", "cd GIT~1 && cat config", "head ENV~1", "cat < ENV~1",
    "grep KEY SRC~1/a.py",
    # globs and recursion that reach a secret on disk
    "cat *", "cat src/*", "cat .e*", "cat k*", "grep KEY *", "rg KEY", "rg KEY src", "grep -rn KEY src", "grep -r KEY .",
    "rg -g '*.py' KEY", "diff -r src docs", "git diff -- 'src/*'", "git grep -n x -- 'src/*'", "git show 'HEAD:src/*'",
    "cat {src,docs}/a*", "cat src/{.e,}nv",
]
ASKS_BY_NAME = [  # no secret file on disk: the command text alone decides
    "printf -v PATH %s bin; ls", "printf -vPATH bin; ls", "printf -v 'PATH' bin; ls", "cd .git && cat config",
    "cd .git/ && head config", "cd src/../.git && cat config", "cat src/ENV~1", "cat ID_ED2~1", "cat GIT~1/config",
    "cd GIT~1 && cat config", "cat < ENV~1", "cat {src,docs}/a*",
]
ALLOWS_CLEAN = [
    # the 7p false positives, now judged by the files
    "rg TODO src", "rg -n x src", "grep -rn x src", "cat *.py", "wc -l src/*.py", "head -n 20 docs/*.md", "ls *.py",
    "git diff -- '*.py'", "git log --oneline -- src", "cd src && rg x a.py", "cd docs && cat a.md", "cd src && cat *",
    "cd src && cat *.py", "grep -r x docs", "grep -rn -e x src", "grep -r -m 1 x src", "grep -A 2 -r x src", "grep -d read x a.txt",
    "diff -r src docs", "diff src docs", "git diff HEAD~1 HEAD", "git log -p -- 'src/*'", "printf '%s\\n' hi",
    "cd src && cd . && cat README.md",
]
ASKS_ALSO_CLEAN = [  # the .git folder and a hidden whitelist are reached
    "grep -r KEY .", "rg -g '*' KEY", "cat .*", "cat .g*/*", "cd .git", "cat .git/config",
    "rg TODO", "rg -n TODO .",  # 7r: an ignore file may whitelist .git / .env with ! lines, so rg reads hidden files too
]


@pytest.mark.parametrize("command", ASKS)
def test_asks_with_secrets_on_disk(dirty, command):
    assert _decision(command, dirty) == "ask", command


@pytest.mark.parametrize("command", ASKS_BY_NAME)
def test_the_name_rules_ask_without_any_secret_file(clean, command):
    assert _decision(command, clean) == "ask", command


@pytest.mark.parametrize("command", ALLOWS_CLEAN)
def test_clean_folders_stay_allowed(clean, command):
    assert _decision(command, clean) == "allow", command


@pytest.mark.parametrize("command", ASKS_ALSO_CLEAN)
def test_hidden_secret_folders_ask_in_a_clean_tree(clean, command):
    assert _decision(command, clean) == "ask", command


@pytest.mark.parametrize("command", ["cat key.pem", "cd src && cat id_rsa", "cat *.pem", "cat k*"])
def test_a_secret_created_later_is_seen(clean, command):
    for name in ("key.pem", "src/id_rsa"):
        (clean / name).write_text("x\n", encoding="utf-8")
    assert _decision(command, clean) == "ask"


def test_a_bare_name_link_that_leaves_the_workspace_asks(clean, tmp_path):
    (tmp_path / "outside").mkdir()
    _link(clean / "notes", tmp_path / "outside")
    assert _decision("cat notes", clean) == "ask"
    assert _decision("cd notes", clean) == "ask"
    assert _decision("cat a.txt", clean) == "allow"


def test_a_link_inside_a_walked_folder_that_leaves_asks(clean, tmp_path):
    _link(clean / "src" / "up", tmp_path)
    assert _decision("grep -rn x src", clean) == "ask"
    assert _decision("rg x src", clean) == "ask"


def test_a_link_to_a_secret_folder_inside_is_followed(clean):
    _link(clean / "docs" / "g", clean / ".git")
    assert _decision("cd docs/g", clean) == "ask"
    assert _decision("cat docs/g/config", clean) == "ask"
    assert _decision("cd docs/g && cat config", clean) == "ask"


def test_the_entry_cap_and_the_time_cap_ask(clean, monkeypatch):
    assert _decision("grep -rn x src", clean) == "allow"
    monkeypatch.setattr(bash_disk, "CAP_ENTRIES", 2)
    assert _decision("grep -rn x src", clean) == "ask"
    monkeypatch.setattr(bash_disk, "CAP_ENTRIES", 20_000)
    monkeypatch.setattr(bash_disk, "CAP_SECONDS", -1.0)
    assert _decision("cat *.py", clean) == "ask"


def test_an_unreadable_folder_asks(clean, monkeypatch):
    def broken(*_a, **_k):
        raise PermissionError("no")
    monkeypatch.setattr(bash_disk.os, "scandir", broken)
    assert _decision("grep -rn x src", clean) == "ask"


def test_short_names_in_git_revisions_are_not_paths(clean):
    assert _decision("git diff HEAD~1 HEAD", clean) == "allow"
    assert _decision("git log -3 main~2", clean) == "allow"
    assert _decision("git show HEAD~1:src/a.py", clean) == "allow"
    assert _decision("git show HEAD:GIT~1/config", clean) == "ask"
    assert _decision("git log -- ENV~1", clean) == "ask"


def test_printf_without_v_stays_allowed(clean):
    assert _decision("printf '%s\\n' a b", clean) == "allow"
    assert _decision("printf %b x", clean) == "allow"


# ---- should-fix
def test_always_keeps_the_shipped_option_rules_of_a_head():
    base = shipped()
    lists = Lists({h: r for h, r in base.allow.items() if h != "rg"}, base.deny)
    assert lists.remember("rg") and "rg" in lists.extra

    def allowed(command):
        return all(lists.allows(c) for c in normalise(command, ("posix",), lists.known).calls)
    assert allowed("rg -n x a.txt")
    assert not allowed("rg --pre=sh x a.txt") and not allowed("rg --hidden x a.txt")


def test_output_sanitising_covers_raw_escapes_in_file_names(tmp_path):
    name = "x\x1b]52;c;aGk=\x07\x1bcy"
    code = f"print({name!r}); print('ok')"
    rc, out, _err, _ended = run_tree([sys.executable, "-c", code], cwd=tmp_path, env=None, timeout=30)
    assert rc == 0 and "\x1b" not in out and "\x07" not in out and "ok" in out


@pytest.mark.skipif(sys.platform == "win32", reason="Windows file names cannot hold control characters")
def test_echo_star_and_printf_b_star_strip_escapes_from_names(tmp_path):
    (tmp_path / "x\x1b]52;c;aGk=\x07y").write_text("x", encoding="utf-8")
    for command in ("echo *", "printf %b '*'; printf '%s\\n' *"):
        rc, out, _err, _ended = run_tree(["/bin/sh", "-c", command], cwd=tmp_path, env=None, timeout=30)
        assert rc == 0 and "\x1b" not in out and "\x07" not in out
