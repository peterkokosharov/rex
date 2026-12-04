# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 3: ``vcs.push`` and ``vcs.sync`` are decided in the security manager, in every mode."""

import pytest

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.permissions.actions import SecurityManager, action_for
from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules
from ai_runtime_rex.core.permissions.vcs_remote import remote_actions

PUSH = ["git push", "git push origin main", "cd x && git -C . push -f", "GIT_X=1 git  push", "/usr/bin/git push",
        "git -c alias.x=push x", "env git push", "git --no-pager push"]
SYNC = ["git fetch", "git pull --rebase", "git remote add o u", "git remote set-url o u", "git fetch && ls"]
HARMLESS = ["git status", "git remote -v", "echo git push", "git commit -m 'git push'", "git log", "ls"]


def _check(command, mode, cfg=None):
    rules = PermissionRules(cfg or {}, "/ws", persist=False)
    return SecurityManager(rules).check(action_for("bash", {"command": command}, "/ws"), mode)


@pytest.mark.parametrize("mode", ["local", "guard", "sandbox"])
@pytest.mark.parametrize("command", PUSH + SYNC)
def test_push_and_sync_are_denied_by_default_in_every_mode(command, mode):
    verdict = _check(command, mode)
    assert verdict.decision == R.DENY and ("vcs.push" in verdict.reason or "vcs.sync" in verdict.reason)


@pytest.mark.parametrize("mode", ["local", "guard"])
@pytest.mark.parametrize("command", HARMLESS)
def test_other_commands_are_not_touched(command, mode):
    assert _check(command, mode).decision != R.DENY


def test_actions_are_named():
    assert remote_actions("git push") == ["vcs.push"] and remote_actions("git fetch") == ["vcs.sync"]
    assert remote_actions("git fetch; git push") == ["vcs.push", "vcs.sync"]


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_a_rule_with_a_spec_is_the_opt_in(mode):
    allowed = _check("git push origin main", mode, {"allow": ["bash(git push*)"]})
    assert allowed.decision == R.ALLOW
    assert _check("git fetch", mode, {"ask": ["bash(git fetch*)"]}).decision == R.ASK
    assert _check("git push", mode, {"allow": ["bash(git push*)"], "deny": ["bash(git push*)"]}).decision == R.DENY


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_a_bare_bash_allow_is_not_an_opt_in(mode):
    assert _check("git push", mode, {"allow": ["bash"]}).decision == R.DENY


@pytest.mark.parametrize("unsafe_local", [True, False])
def test_the_gate_denies_in_local_and_guard_mode(unsafe_local):
    class Cfg(dict):
        def get(self, key, default=None):
            return {"cli.unsafe_local_tools": unsafe_local}.get(key, default)

    gate = PermissionGate.from_config(Cfg(), workspace="/ws", persist=False)
    for command in ("git push", "git pull", "git remote add x y"):
        decision = gate.check("bash", {"command": command})
        assert not decision.allowed and decision.source == "rule"
