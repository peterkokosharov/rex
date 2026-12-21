# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The shipped bash allow / deny data files (security step 7g): they parse, hold no launcher, and ship in every package."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from rex_tools.permissions import cmd_lists
from rex_tools.permissions.bash_words import _INTERPRETERS, _WRAPPERS
from rex_tools.permissions.cmd_lists import parse

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "rex_tools" / "rex_tools" / "permissions" / "data"
FILES = ("bash-allow.txt", "bash-deny.txt")
# Commands that start other commands: never on the allowed list unless the line carries a `not` / `sub` rule.
LAUNCHERS = set("""xargs env nice timeout ssh scp rsync make cmake ninja npm npx yarn pnpm pip pip3 uv pytest tox nox mvn
gradle cargo go dotnet msbuild sed awk gawk perl python node parallel tmux screen expect watch nohup setsid at batch
crontab schtasks forfiles conhost pcalua start cmd powershell pwsh wsl""".split())
RULED = {"find", "git", "rg"}
# Heads whose options or second argument can write a file, run a program or print the environment: not allowed at all.
REMOVED = {"sort", "uniq", "xxd", "tree", "jq", "date", "file"}


def _allow():
    return parse((DATA / "bash-allow.txt").read_text(encoding="utf-8"), "bash-allow.txt", False)


def _deny():
    return parse((DATA / "bash-deny.txt").read_text(encoding="utf-8"), "bash-deny.txt", True)


def test_shipped_files_parse_and_load():
    assert _allow() and _deny()
    assert not cmd_lists.shipped().degraded
    assert len(_allow()) > 90 and len(_deny()) > 95


def test_no_head_is_in_both_files():
    assert not set(_allow()) & set(_deny())


def test_allowed_list_holds_no_launcher():
    allow = _allow()
    banned = (set(_WRAPPERS) | set(_INTERPRETERS) | LAUNCHERS) & set(allow)
    assert not banned, f"launchers on the allowed list: {sorted(banned)}"
    assert not [h for h in allow if h.startswith("git-")]


@pytest.mark.parametrize("head", sorted(RULED))
def test_heads_that_can_run_or_write_carry_rules(head):
    assert any(r.kind in ("not", "sub", "only") for r in _allow()[head])


def test_heads_with_write_options_are_not_allowed():
    assert not REMOVED & set(_allow()), sorted(REMOVED & set(_allow()))
    always = cmd_lists.shipped().always  # 7p: "a" persists only these read-only heads (an allow-list, not a block-list)
    assert always and always <= set(_allow()) and not always & REMOVED
    assert not always & {"awk", "sed", "make", "npm", "rm", "curl", "ssh", "docker", "git", "crontab", "schtasks", "find",
                         "sqlite3", "less", "man", "patch", "tar", "java", "pytest", "robocopy", "xcopy", "copy"}


def test_cwd_does_not_matter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cmd_lists.shipped.cache_clear()
    try:
        assert not cmd_lists.shipped().degraded
    finally:
        cmd_lists.shipped.cache_clear()


@pytest.mark.parametrize("bad", ["ls bogus x", "ls sub", "git sub a||b", "ls not"])
def test_parser_names_file_and_line(bad):
    with pytest.raises(ValueError, match=r"x\.txt:2"):
        parse("ls\n" + bad + "\n", "x.txt", False)


def test_deny_file_needs_a_section():
    with pytest.raises(ValueError, match="entry before the first"):
        parse("reboot\n", "d.txt", True)
    with pytest.raises(ValueError, match="unknown section"):
        parse("[nope]\nreboot\n", "d.txt", True)


def test_pyproject_and_payload_ship_both_files():
    for path in ("rex_tools/pyproject.toml", "pyproject.toml"):
        cfg = tomllib.loads((ROOT / path).read_text(encoding="utf-8"))
        assert "permissions/data/*.txt" in cfg["tool"]["setuptools"]["package-data"]["rex_tools"], path
    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    listed = {f["src"]: f["dest"] for f in app["payload"]["file"]}
    for name in FILES:  # the Windows zip; the deb is built from the same payload
        assert listed[f"rex_tools/rex_tools/permissions/data/{name}"] == f"rex_tools/permissions/data/{name}"
        assert (DATA / name).is_file()
    deb = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    assert 'cp -a "$ROOT/rex_tools/rex_tools" "$PYDIR/"' in deb  # the whole folder, data files included


def test_missing_or_corrupt_files_fail_closed(monkeypatch):
    def broken(name):
        raise OSError("gone")
    cmd_lists.shipped.cache_clear()
    monkeypatch.setattr(cmd_lists, "_read", broken)
    try:
        lists = cmd_lists.shipped()
        assert lists.degraded and not lists.allow and "reboot" in lists.deny and "sudo" in lists.deny
    finally:
        cmd_lists.shipped.cache_clear()
    monkeypatch.setattr(cmd_lists, "_read", lambda name: "this is [not valid\nls bogus\n")
    try:
        assert cmd_lists.shipped().degraded
    finally:
        cmd_lists.shipped.cache_clear()
