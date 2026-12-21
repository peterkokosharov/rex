# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7p (Opus re-review of 7o): an allowed head asks for an argument shape that could reach a secret
file. M1 recursive reads over folders, M2 globs, M3 brace groups, M4 ``cd``; S1 "always" only for read-only heads;
S2 more secret names; S3 ``fc``, ``--show-signature``, ``&>/dev/null``. Harmless forms must stay allowed."""

import pytest

from rex_tools.permissions import cmd_lists
from rex_tools.permissions.bash_policy import bash_verdict
from rex_tools.permissions.cmd_lists import Lists, shipped
from rex_tools.permissions.secret_paths import names_secret


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / ".git").mkdir()
    for name in ("src/.env", "src/id_rsa", "src/a.py", "key.pem", "id_ed25519", "README.md", "id_rsa.py", "a_key.pem"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    return tmp_path


def _decision(command, ws, shell="bash"):
    return bash_verdict(command, shell, shipped(), str(ws)).decision


ASKS = [
    # M1: recursive reads over a folder (also with root-check spellings), rg with no path, diff over folders
    "grep -r KEY src", "grep -r KEY src/..", "grep -r KEY ./.", "grep -r KEY .///", "grep -r KEY ././", "grep -r KEY */",
    "grep -r KEY [s]rc", "grep -r KEY ''", "grep -r KEY {src,docs}", "grep -R KEY src", "grep --di=recurse KEY src",
    "rg KEY", "rg KEY src", "rg KEY src/..", "rg -n KEY src/", "rg -e KEY -g '*.py' src",
    "rg -g '*.py' KEY", "diff -Nr src docs", "diff -r src docs", "diff src docs", "git diff --no-index src docs",
    "git diff --no-index a b",
    # M2: globs
    "cat *", "head -n 99 *", "cat src/*", "cat */*", "grep KEY *", "strings *", "base64 *", "base64 k*", "cat k*",
    "cat key.p?m", "cat key.*", "cat [k]ey.pem", "find . -name *.py", "wc -l *.py",
    # M3: brace groups
    "cat src/{.e,}nv", "cat src/.e{n,}v", "cat .{e,}nv", "cat {.,}env", "cat {a..c}",
    # M4: cd
    "cd; cat .config/gh/hosts.yml", "cd; grep -r oauth .config", "cd -P; cat .bash_history", "cd --; cat x",
    "cd ''; cat x", "cd -L && cat .gitconfig", "cd - && cat x", "cd ~", "cd ..", "cd src extra", "cd $HOME",
    "cd src; cd -; cat x", "(cd ..; cat x)", "cd src/* && ls",
    # git pathspec globs
    "git log -p -- '*.py'", "git diff -- 'src/*'", "git grep -n foo -- 'src/*'", "git show 'HEAD:src/*'",
    # S2: more secret names (the gate asks in normal mode)
    "cat src/.envrc", "cat src/id_rsa_github", "cat id_rsa2", "cat id_ed25519_sk", "cat id_rsa-cert", "cat src/.env1",
    "cat src/.env-", "cat src/.env_bak", "cat src/.env#", "cat '#.env#'", "cat .env",
    # S3
    "fc -l", "git log --show-signature", "git show --show-sig HEAD", "git log --format=%G?", "git log --pretty=%GG",
]
ALLOWS = [
    "ls", "ls -la", "cat README.md", "grep -n foo src/a.py", "grep -n KEY README.md", "grep 'a*b' README.md",
    "grep -n foo README.md src/a.py", "rg x README.md", "rg -n x src/a.py", "rg -e foo -g '*.py' README.md",
    "rg --files", "diff a b", "diff README.md src/a.py", "git status", "git diff --stat", "git diff HEAD~1 HEAD",
    "git log --oneline -5", "git grep -n 'a*b'", "git ls-files '*.py'", "find . -name '*.py'", "ls src/*.txt",
    "echo *", "cd src && ls", "cd src", "cd . && cat README.md", "cat < README.md", "cat id_rsa.pub", "echo hi &>/dev/null",
    "echo hi >/dev/null", "git log --pretty=%H -3", "pwd",
    # 7q: judged by the files (were ASKS in 7p): a file that is not there or harmless, a folder without secrets
    "grep -r KEY a.py", "cd src && rg KEY a.py", "cd src && diff a b", "rg KEY docs", "grep -rn KEY docs",
]


@pytest.mark.parametrize("command", ASKS)
def test_unsafe_shapes_ask(ws, command):
    assert _decision(command, ws) == "ask", command


@pytest.mark.parametrize("command", ALLOWS)
def test_harmless_forms_stay_allowed(ws, command):
    assert _decision(command, ws) == "allow", command


def test_git_diff_of_two_paths_outside_a_repository_asks(tmp_path):
    (tmp_path / "src").mkdir()
    assert _decision("git diff src docs", tmp_path) == "ask"
    assert _decision("git diff --stat", tmp_path) == "allow"


def test_quoted_and_unquoted_globs_differ(ws):
    assert _decision("grep 'a.*b' README.md", ws) == "allow"
    assert _decision("grep a* README.md", ws) == "ask"  # a_key.pem is a secret name
    assert _decision("grep \"a*b\" README.md", ws) == "allow"
    assert _decision("grep a\\*b README.md", ws) == "allow"  # an escaped star is a literal star


def test_a_cd_into_a_symlink_that_leaves_the_workspace_asks(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    try:
        (ws / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert _decision("cd link", ws) == "ask"


def test_recursive_rg_over_a_symlinked_folder_asks(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    try:
        (ws / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert _decision("rg KEY link", ws) == "ask"


# ---- S1: "always" persists read-only heads only
@pytest.mark.parametrize("head", ["sqlite3", "psql", "less", "man", "vimdiff", "patch", "split", "iconv", "cpio", "java",
                                  "gcc", "pytest", "brew", "apt", "aws", "socat", "nmap", "tmux", "open", "pandoc",
                                  "certutil", "reg", "robocopy", "copy", "del", "attrib", "make", "awk", "sed", "rm",
                                  "curl", "git", "docker", "sort", "find", "mytool", "bash", "sudo", "env"])
def test_always_refuses_everything_that_is_not_a_read_only_head(head):
    lists = Lists(shipped().allow, shipped().deny)
    assert not lists.remember(head)
    assert head not in lists.extra


def test_always_accepts_a_read_only_head_and_only_those():
    lists = Lists(shipped().allow, shipped().deny)
    assert lists.always and {"ls", "cat", "grep", "rg", "pwd", "echo"} <= lists.always
    assert not lists.always & {"find", "git", "sort", "uniq", "tar", "cd", "sed", "awk"}
    assert lists.remember("cat") and "cat" in lists.extra


def test_always_writes_a_read_only_head_to_the_user_file(tmp_path):
    base = shipped()
    allow = {h: r for h, r in base.allow.items() if h != "cat"}  # as if cat were not on the list yet
    lists = Lists(allow, base.deny, user_file=tmp_path / "state" / "bash-allow.txt")
    assert lists.remember("cat") and "cat" in lists.extra
    assert (tmp_path / "state" / "bash-allow.txt").read_text(encoding="utf-8").split() == ["cat"]
    assert not lists.remember("tar") and (tmp_path / "state" / "bash-allow.txt").read_text(encoding="utf-8").split() == ["cat"]


def test_a_user_file_cannot_extend_the_always_set(tmp_path):
    text = "[always-ok]\nmytool\n"
    mine = cmd_lists.parse(text, "u.txt", False)
    assert "[always]" in mine  # parsed, but cmd_overrides skips it: see test_bash_overrides
    lists = Lists(shipped().allow, shipped().deny)
    assert "mytool" not in lists.always and not lists.remember("mytool")


def test_a_head_named_like_the_always_key_is_not_allowed():
    lists = shipped()
    from rex_tools.permissions.cmd_norm import normalise
    for call in normalise("[always] x", ("posix",), lists.known).calls:
        assert not lists.allows(call)


# ---- S2: names
@pytest.mark.parametrize("name", [".envrc", ".env1", ".env-", ".env_bak", ".env#", "#.env#", ".#.env", "id_rsa_github",
                                  "id_rsa2", "id_ed25519_sk", "id_rsa-cert", "id_dsa_old", "id_ecdsa-x", "a/b/.env.local",
                                  "prod.env.bak", ".env", "id_rsa"])
def test_more_secret_names(name):
    assert names_secret(name), name


@pytest.mark.parametrize("name", ["id_rsa.pub", "id_rsa-cert.pub", ".env.example", ".env.sample", "README.md", "environment.md",
                                  "src/a.py"])
def test_harmless_names_stay_harmless(name):
    assert not names_secret(name), name


# ---- S3
def test_fc_is_a_cmd_tool_only(ws):
    assert _decision("fc -l", ws, "bash") == "ask"
    assert _decision("fc a b", ws, "cmd") == "allow"


def test_redirect_to_dev_null_is_the_same_in_every_spelling(ws):
    for command in ("echo hi &>/dev/null", "echo hi > /dev/null", "echo hi 2>&1", "echo hi 2>/dev/null"):
        assert _decision(command, ws) == "allow", command
