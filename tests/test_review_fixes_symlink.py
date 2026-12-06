# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Opus review 2026-11-30 #13: a symlink must not get past a fileops deny rule."""

from __future__ import annotations

import os
import subprocess

import pytest

from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules

CFG = {"deny": ["fileops(read:secrets/**)", "edit(secrets/**)"]}


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "key.txt").write_text("k", encoding="utf-8")
    try:
        os.symlink(tmp_path / "secrets", tmp_path / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("symlinks not available")
        # Windows without the symlink privilege: a directory junction resolves the same way in realpath
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "link"), str(tmp_path / "secrets")],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        if done.returncode != 0:
            pytest.skip("neither symlink nor junction available")
    return tmp_path


def test_symlink_does_not_bypass_read_deny(ws):
    r = PermissionRules(CFG, str(ws), persist=False)
    for args in ({"operation": "read", "path": "link/key.txt"}, {"operation": "list", "path": "link"},
                 {"operation": "grep", "path": "link", "pattern": "k"}):
        assert r.evaluate("fileops", args, "guard").decision == R.DENY, args


def test_symlink_does_not_bypass_edit_deny(ws):
    r = PermissionRules(CFG, str(ws), persist=False)
    assert r.evaluate("edit", {"path": "link/key.txt"}, "guard").decision == R.DENY


def test_plain_paths_unchanged(ws):
    (ws / "ok.txt").write_text("x", encoding="utf-8")
    r = PermissionRules(CFG, str(ws), persist=False)
    assert r.evaluate("fileops", {"operation": "read", "path": "ok.txt"}, "guard").decision == R.ALLOW
