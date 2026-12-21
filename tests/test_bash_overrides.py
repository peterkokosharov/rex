# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The override files of the bash lists (security step 7h): user and project files, ``opt-in``, ``!HEAD``, fail closed,
and the persistent "always" answer."""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS, DenyAsker, PermissionGate
from ai_runtime_rex.core.config import Config
from rex_tools.host import state_home
from rex_tools.permissions import cmd_overrides, own_paths
from rex_tools.permissions.actions import SecurityManager, action_for
from rex_tools.permissions.bash_policy import bash_verdict
from rex_tools.permissions.cmd_overrides import ALLOW_FILE, DENY_FILE, PROJECT_DIR, for_workspace
from rex_tools.permissions.rules import PermissionRules


@pytest.fixture
def ws(tmp_path):
    path = tmp_path / "ws"  # the test state folder (HOME) lies in tmp_path, outside the workspace
    path.mkdir()
    return path


def _user(name, text):
    state = state_home()
    state.mkdir(parents=True, exist_ok=True)
    (state / name).write_text(text, encoding="utf-8")
    cmd_overrides._ACTIVE.clear()  # the files are read once per process


def _project(ws, name, text):
    (ws / PROJECT_DIR).mkdir(exist_ok=True)
    (ws / PROJECT_DIR / name).write_text(text, encoding="utf-8")
    cmd_overrides._ACTIVE.clear()


def _verdict(ws, command, shell="bash"):
    return bash_verdict(command, shell, for_workspace(str(ws)), str(ws))


def _check(ws, command, skip=False):
    manager = SecurityManager(PermissionRules(workspace=str(ws)), bash_asks=True, skip=skip, shell="bash", lists=True)
    return manager.check(action_for("bash", {"command": command}, str(ws)))


def test_no_files_means_the_shipped_lists(ws):
    assert _verdict(ws, "ls").decision == "allow" and _verdict(ws, "mytool").decision == "ask"
    assert not for_workspace(str(ws)).warnings


def test_user_allow_file_adds_a_command_and_bang_removes_one(ws):
    _user(ALLOW_FILE, "# mine\nmytool\n!wc\n")
    assert _verdict(ws, "mytool all").decision == "allow"
    assert _verdict(ws, "wc -l x").decision == "ask"


def test_user_allow_cannot_allow_a_denied_head_or_bad_lines(ws):
    _user(ALLOW_FILE, "reboot\nfoo bogus x\nmytool\n")
    lists = for_workspace(str(ws))
    assert _verdict(ws, "reboot").decision == "deny"
    assert _verdict(ws, "mytool").decision == "allow"  # the good line survives
    assert any("reboot" in w for w in lists.warnings) and any("bogus" in w for w in lists.warnings)


def test_project_deny_file_adds_a_deny_user_deny_too(ws):
    _project(ws, DENY_FILE, "ls\n")
    _user(DENY_FILE, "[power]\nmytool\n")
    assert _verdict(ws, "ls").decision == "deny" and _verdict(ws, "mytool").decision == "deny"
    assert _verdict(ws, "pwd").decision == "allow"
    assert _check(ws, "ls", skip=True).decision.name == "DENY"


def test_project_allow_file_changes_nothing_and_warns_once(ws, caplog):
    _project(ws, ALLOW_FILE, "mytool\n")
    with caplog.at_level("WARNING", logger="rex.permissions"):
        assert _verdict(ws, "mytool").decision == "ask"
        assert _verdict(ws, "mytool").decision == "ask"
    assert [r for r in caplog.records if "project cannot add" in r.getMessage()].__len__() == 1


def test_nothing_removes_a_shipped_deny(ws):
    _user(ALLOW_FILE, "!sudo\n!reboot\nopt-in reboot\nreboot\n")
    assert _verdict(ws, "reboot").decision == "deny"
    assert any("opt-in" in w for w in for_workspace(str(ws)).warnings)


def test_opt_in_sudo_asks_in_normal_mode_and_is_denied_under_skip(ws):
    assert _check(ws, "sudo apt-get update").decision.name == "DENY"
    _user(ALLOW_FILE, "opt-in sudo\n")
    normal = _check(ws, "sudo apt-get update")
    assert normal.decision.name == "ASK" and normal.source == "list" and normal.rule is None
    assert _check(ws, "sudo apt-get update", skip=True).decision.name == "DENY"
    assert _check(ws, "reboot").decision.name == "DENY"  # only privilege heads can be opted in


@pytest.mark.parametrize("text", ["[power\nls\n", "[bogus]\nls\n", "ls zzz x\n", "ls sub\n"])
def test_malformed_deny_file_fails_closed(ws, text):
    _project(ws, DENY_FILE, "[power]\npwd\n" + text)
    assert _verdict(ws, "pwd").decision == "deny"  # the good lines were kept
    verdict = _verdict(ws, "echo hi")
    assert verdict.decision == "deny" and DENY_FILE in verdict.reason


def test_oversized_or_binary_files_are_bad(ws):
    _user(ALLOW_FILE, "mytool\n" + "x\n" * 2100)
    assert _verdict(ws, "mytool").decision == "ask"  # allow file ignored
    _user(DENY_FILE, "# c\n" * 2100)
    assert _verdict(ws, "echo hi").decision == "deny"
    (state_home() / ALLOW_FILE).write_bytes(b"\xff\xfe\x00bad")
    cmd_overrides._ACTIVE.clear()
    assert any("ignored" in w for w in for_workspace(str(ws)).warnings)


def test_user_allow_file_inside_the_workspace_is_ignored(tmp_path, monkeypatch):
    work = tmp_path / "w"
    (work / "state").mkdir(parents=True)
    monkeypatch.setenv("AI_REX_STATE_DIR", str(work / "state"))
    (work / "state" / ALLOW_FILE).write_text("mytool\n", encoding="utf-8")
    assert _verdict(work, "mytool").decision == "ask"
    assert any("inside the workspace" in w for w in for_workspace(str(work)).warnings)


def test_always_answer_for_an_unlisted_command_is_a_one_time_yes_and_writes_nothing(ws):
    gate = PermissionGate.from_config(Config({"cli": {"unsafe_local_tools": True}}), workspace=str(ws), persist=False,
                                      asker=type("A", (), {"ask": lambda self, r: ALLOW_ALWAYS})())
    assert gate.check("bash", {"command": "mytool test"}).allowed
    assert gate.check("bash", {"command": "env ls"}).allowed  # a wrapper: asked, never written
    assert not (state_home() / ALLOW_FILE).exists()  # 7p: only read-only heads are written; mytool was a one-time yes
    cmd_overrides._ACTIVE.clear()  # a new process
    again = PermissionGate.from_config(Config({"cli": {"unsafe_local_tools": True}}), workspace=str(ws), persist=False,
                                       asker=DenyAsker())
    assert not again.check("bash", {"command": "mytool test"}).allowed


def test_the_user_files_are_protected_from_tools(ws):
    for name in (ALLOW_FILE, DENY_FILE):
        path = (state_home() / name).as_posix()
        assert own_paths.protected_own_path("edit", {"path": path}, str(ws))
        assert own_paths.protected_own_path("bash", {"command": f"echo x >> {path}"}, str(ws))
