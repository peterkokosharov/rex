# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""A ``bash(git push*)`` deny rule must also see ``--no-advice`` and a command-line alias (review LOW)."""

import pytest

from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.git_opts import strip_git_options
from ai_runtime_rex.core.permissions.rules import PermissionRules


@pytest.mark.parametrize("cmd", [
    "git --no-advice push", "git --no-advice push origin main", "git -c alias.x=push x",
    "git -c alias.x=push x origin", "git -c advice.a=false -c alias.p=push p", "git -c alias.x='!git push' x",
])
def test_push_is_denied(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", ["git --no-advice status", "git -c alias.x=status x", "git -c user.name=a log"])
def test_other_git_commands_are_not_denied(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision != R.DENY


def test_shell_alias_resolves_to_its_command():
    assert strip_git_options(["git", "-c", "alias.x=!rm -rf /", "x"]) == ["rm", "-rf", "/"]


@pytest.mark.parametrize("cmd", [
    "git -c alias.p=push P", "git -c alias.X=push x", "git -c alias.a=b -c alias.b=push a",
    "git -c alias.A=B -c alias.b=push a",
])
def test_alias_case_and_chain_resolve_to_push(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", [
    "git --config-env=alias.p=X p", "git -c include.path=/tmp/x status", "git -c includeIf.gitdir:/a/.path=/x log",
    "git -c alias.p=p p", "GIT_CONFIG_COUNT=1 git status", "env GIT_CONFIG_PARAMETERS=x git log",
    "GIT_CONFIG_KEY_0=alias.p git status", "echo hi; GIT_CONFIG_VALUE_0=push git status",
])
def test_config_injection_is_denied_without_any_rule(cmd):
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


def test_config_env_variables_in_the_env_argument_are_denied():
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": "git status", "env": {"GIT_CONFIG_COUNT": "1"}},
                      "guard").decision == R.DENY
