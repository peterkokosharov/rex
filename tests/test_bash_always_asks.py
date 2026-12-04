# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 14: bash (shell.exec) is never auto-allowed; role profiles keep their allow-listed commands."""

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS, ALLOW_ONCE, PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.permissions.actions import SecurityManager, action_for
from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules

MODES = {"local": True, "guard": False}


class Answer:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask(self, request):
        self.asked.append(request)
        return self.answer


def _gate(local, extra=None, asker=None):
    data = {"cli": {"unsafe_local_tools": local}, **(extra or {})}
    return PermissionGate.from_config(Config(data), asker=asker, workspace="/ws", persist=False)


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("command", ["ls", "pytest tests", "git status", "echo hi"])
def test_every_bash_call_asks_even_with_an_allow_rule(local, command):
    asker = Answer(ALLOW_ONCE)
    gate = _gate(local, {"permissions": {"allow": ["bash", "bash(*)", "bash(ls*)", "bash(pytest*)"]}}, asker)
    assert gate.check("bash", {"command": command}).allowed
    assert len(asker.asked) == 1


@pytest.mark.parametrize("local", [True, False])
def test_without_an_asker_bash_is_denied(local):
    gate = _gate(local, {"permissions": {"allow": ["bash(ls*)"]}})
    decision = gate.check("bash", {"command": "ls"})
    assert not decision.allowed


def test_guard_mode_default_allow_now_asks():
    asker = Answer("deny")
    assert not _gate(False, asker=asker).check("bash", {"command": "ls"}).allowed and len(asker.asked) == 1


@pytest.mark.parametrize("local", [True, False])
def test_allow_rules_for_bash_are_rejected_at_load_with_a_message(local):
    notes = []
    perms = {"allow": ["bash(ls*)", "fileops(read:**)"]}
    gate = PermissionGate.from_config(Config({"cli": {"unsafe_local_tools": local}, "permissions": perms}),
                                      workspace="/ws", persist=False, notify=lambda k, t: notes.append(t))
    assert [r.text for r in gate.rules.allow] == ["fileops(read:**)"]
    assert any("bash(ls*)" in e and "always asks" in e for e in gate.rules.errors)
    assert any("always asks" in n for n in notes)


def test_an_always_answer_for_bash_is_never_stored_as_a_rule():
    asker = Answer(ALLOW_ALWAYS)
    gate = _gate(True, asker=asker)
    assert gate.check("bash", {"command": "ls"}).allowed
    assert gate.rules.allow == [] and gate.check("bash", {"command": "ls"}).allowed and len(asker.asked) == 2


def test_other_tools_are_unchanged():
    gate = _gate(False, {"permissions": {"allow": ["fileops(read:**)"]}})
    assert gate.check("fileops", {"operation": "read", "path": "a"}).allowed


def test_deny_and_ask_rules_for_bash_still_apply():
    asker = Answer(ALLOW_ONCE)
    gate = _gate(False, {"permissions": {"deny": ["bash(rm *)"]}}, asker)
    assert not gate.check("bash", {"command": "rm -rf x"}).allowed and asker.asked == []


def test_a_remote_git_command_is_denied_not_asked():
    asker = Answer(ALLOW_ONCE)
    assert not _gate(False, asker=asker).check("bash", {"command": "git push"}).allowed and asker.asked == []


def test_mentioning_an_env_name_in_a_commit_message_is_no_longer_denied():
    rules = PermissionRules({}, "/ws", persist=False)
    for mode in ("local", "guard", "sandbox"):
        verdict = SecurityManager(rules, bash_asks=True).check(
            action_for("bash", {"command": 'git commit -m "fix PAGER bug"'}, "/ws"), mode)
        assert verdict.decision == R.ASK


def test_a_role_profile_keeps_its_allow_listed_commands():
    from lib_runtime_rex.profile import load_profile
    for name, command in (("kurt", "git status"), ("elsa", "pytest -q")):
        profile = load_profile(name)
        overrides = profile.overrides()
        assert overrides["permissions"]["profile_bash_allow"] is True
        config = Config({})
        for key, value in overrides.items():
            config.set(key, value)
        gate = PermissionGate.from_config(config, workspace="/ws", persist=False)  # no asker, like a Runtime
        assert gate.check("bash", {"command": command}).allowed, name
        assert not gate.check("bash", {"command": "rm -rf x"}).allowed
        assert not gate.check("bash", {"command": "git push"}).allowed
