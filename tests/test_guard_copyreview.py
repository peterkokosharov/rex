# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The review list of the copy mode: files a host action runs, held for approval."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ai_runtime_rex.core.guard.copyreview import GitDriven, builtin_reason, git_driven, review_reason

HELD = [
    ".pre-commit-config.yaml", "sub/.pre-commit-config.yaml", ".PRE-COMMIT-CONFIG.YAML", ".pre-commit-hooks.yaml",
    "lefthook.yml", "lefthook-local.yaml", ".lefthook/pre-commit/x.sh", ".husky/pre-commit", "a/.HUSKY/_/husky.sh",
    "package.json", "web/package.json", ".lintstagedrc.json", "lint-staged.config.js", "Makefile", "makefile",
    "GNUmakefile", "rules.mk", "x/y/common.MK", ".envrc", "mise.toml", ".mise.toml", ".tool-versions",
    ".vscode/tasks.json", ".idea/workspace.xml", ".devcontainer/devcontainer.json", ".gitattributes",
    "sub/.gitattributes", ".gitmodules", ".gitconfig",
]
FREE = ["a.py", "README.md", "src/main.c", "docs/package-notes.md", "Makefile.bak", "vscode/settings.json",
        "package.jsonc", "lefthook.txt", ".gitignore"]


@pytest.mark.parametrize("path", HELD)
def test_listed_files_are_held_at_any_depth_and_in_any_case(path):
    assert builtin_reason(path) is not None


@pytest.mark.parametrize("path", FREE)
def test_ordinary_files_are_not_held(path):
    assert builtin_reason(path) is None


def test_git_driven_paths_hold_include_targets_and_the_hooks_folder():
    driven = GitDriven(frozenset({"conf/extra.gitconfig"}), ("tools/hooks/",))
    assert "include.path" in review_reason("Conf/Extra.gitconfig", driven)
    assert "hooksPath" in review_reason("tools/hooks/pre-commit", driven)
    assert review_reason("tools/other", driven) is None


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_git_driven_reads_the_repository_config(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "include.path", "../.gitconfig")
    _git(root, "config", "includeIf.gitdir:/x/.path", "../conf/more.cfg")
    _git(root, "config", "core.hooksPath", "tools/hooks")
    _git(root, "config", "--add", "include.path", "/somewhere/else/outside.cfg")
    driven = git_driven(root)
    assert ".gitconfig" in driven.files and "conf/more.cfg" in driven.files
    assert not any("outside" in f for f in driven.files)
    assert driven.prefixes == ("tools/hooks/",)


def test_git_driven_without_a_repo_is_empty(tmp_path):
    assert git_driven(tmp_path) == GitDriven()


def test_hooks_path_outside_the_workspace_is_not_a_prefix(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "core.hooksPath", str(tmp_path / "elsewhere"))
    assert git_driven(root).prefixes == ()
